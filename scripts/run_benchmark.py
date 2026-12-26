#!/usr/bin/env python3
"""Honest benchmark runner for trusted checked-in C/C++ fixtures.

Each function is run once through the real production verification pipeline
(``app.verification.runner.execute_job``: generate, screen, compile, repair,
execute, coverage, sanitizers, static), followed by the Phase D deterministic
mutation engine (``app.verification.mutation.execute_mutation_suite``).

Modes:
- ``--mode live``: uses the production Groq completion path (temperature 0.2,
  reasoning effort low, 2048 completion cap, model from ``GROQ_MODEL`` or the
  default in ``app.config``). JS runs this personally with his key.
- ``--mode dry-run`` (default): uses a deterministic fake completion function
  and never calls any LLM/network. Output is watermarked and kept under
  ``benchmarks/results/dry-run/`` so it cannot be mistaken for live numbers.

Failures (generation failures, compile failures, failed verdicts, surviving
mutants, missed seeded bugs) stay in the output. There is no cherry-picking or
rerun logic. ``n=1`` per function.

Seeded-bug scoring compares generated test outcomes against corrected fixture
variants *after* generation. Scoring data is never included in any generation
prompt. This script executes native code on the host and is confined to the
checked-in trusted fixture allowlist, exactly like the app's verification
engine; it is not a sandbox.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from app.config import get_groq_model  # noqa: E402
from app.schemas_verification import GeneratedTest, TestSuite  # noqa: E402
from app.verification import executor, fixtures, job_store, mutation, runner  # noqa: E402
from app.verification.runner import (  # noqa: E402
    COMPLETION_MAX_TOKENS,
    COMPLETION_REASONING_EFFORT,
    COMPLETION_TEMPERATURE,
)

SCHEMA_VERSION = 1
RESULTS_ROOT = ROOT / "benchmarks" / "results"
DEFAULT_TIMEOUTS = {"compile_timeout_s": 20, "run_timeout_s": 10}


@dataclass(frozen=True)
class SeededFix:
    bug_id: str
    old: str
    new: str


# SCORING ONLY. Applied only after generation has finished, to distinguish
# tests that pass on a corrected variant from tests that already fail on the
# buggy fixture. Never pass this data to generation prompts or fixture copies.
SEEDED_FIXES: dict[str, dict[str, tuple[SeededFix, ...]]] = {
    "date_utils": {
        "is_leap_year": (
            SeededFix(
                "date_utils::is_leap_year::bug_1",
                "return year % 4 == 0 && year % 100 != 0;",
                "return year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);",
            ),
        ),
    },
    "encoding_utils": {
        "is_valid_parentheses": (
            SeededFix(
                "encoding_utils::is_valid_parentheses::bug_1",
                "            stack.pop_back();",
                "            const char opening = stack.back();\n"
                "            stack.pop_back();\n"
                "            if ((character == ')' && opening != '(') ||\n"
                "                (character == ']' && opening != '[') ||\n"
                "                (character == '}' && opening != '{')) {\n"
                "                return false;\n"
                "            }",
            ),
        ),
    },
    "string_utils": {
        "reverse_string": (
            SeededFix(
                "string_utils::reverse_string::bug_1",
                "for (std::size_t index = value.size(); index > 1; --index) {",
                "for (std::size_t index = value.size(); index > 0; --index) {",
            ),
        ),
        "is_palindrome": (
            SeededFix(
                "string_utils::is_palindrome::bug_1",
                "for (std::size_t left = 0; left + 1 < value.size() / 2; ++left) {",
                "for (std::size_t left = 0; left < value.size() / 2; ++left) {",
            ),
        ),
        "trim": (
            SeededFix(
                "string_utils::trim::bug_1",
                '    const std::size_t first = value.find_first_not_of(" \\t\\n\\r\\f\\v");\n'
                '    if (first == std::string::npos) {\n'
                '        return "";\n'
                '    }\n'
                "    return value.substr(first);",
                '    const std::size_t first = value.find_first_not_of(" \\t\\n\\r\\f\\v");\n'
                '    if (first == std::string::npos) {\n'
                '        return "";\n'
                '    }\n'
                '    const std::size_t last = value.find_last_not_of(" \\t\\n\\r\\f\\v");\n'
                "    return value.substr(first, last - first + 1);",
            ),
        ),
    },
}


def _test(name: str, category: str, intent: str, code: str) -> dict:
    return {"name": name, "category": category, "intent": intent, "code": code}


# Deterministic fake completion suites for tool proof only (never live data).
_FAKE_SUITES: dict[str, list[dict]] = {
    "add": [
        _test("positive values", "functional", "Adds positive integers", "EXPECT_EQ(add(2, 3), 5);"),
        _test("negative values", "functional", "Adds negative integers", "EXPECT_EQ(add(-2, -3), -5);"),
        _test("zero identity", "edge_case", "Zero is the additive identity", "EXPECT_EQ(add(0, 8), 8);"),
        _test("mixed signs", "edge_case", "Opposite signs cancel", "EXPECT_EQ(add(-7, 7), 0);"),
        _test(
            "compile error probe",
            "invalid",
            "Malformed body is repaired through the production repair path",
            "EXPECT_EQ(add(2, 3),);",
        ),
    ],
    "subtract": [
        _test("positive result", "functional", "Subtracts smaller from larger", "EXPECT_EQ(subtract(10, 4), 6);"),
        _test("negative result", "functional", "Subtracts larger from smaller", "EXPECT_EQ(subtract(4, 10), -6);"),
        _test("equal operands", "edge_case", "Equal operands yield zero", "EXPECT_EQ(subtract(5, 5), 0);"),
        _test("zero left", "edge_case", "Zero minus negative is positive", "EXPECT_EQ(subtract(0, -3), 3);"),
        _test("large operands", "invalid", "Large operands remain in range", "EXPECT_EQ(subtract(1000000, 1), 999999);"),
    ],
    "multiply": [
        _test("positive product", "functional", "Multiplies positive integers", "EXPECT_EQ(multiply(6, 7), 42);"),
        _test("mixed sign product", "functional", "Multiplies positive and negative", "EXPECT_EQ(multiply(-3, 4), -12);"),
        _test("zero product", "edge_case", "Anything times zero is zero", "EXPECT_EQ(multiply(0, 12345), 0);"),
        _test("identity product", "edge_case", "One is multiplicative identity", "EXPECT_EQ(multiply(1, -9), -9);"),
        _test("two negatives", "invalid", "Two negatives produce positive", "EXPECT_EQ(multiply(-5, -6), 30);"),
    ],
    "divide": [
        _test("exact division", "functional", "Divides evenly", "EXPECT_NEAR(divide(10.0, 4.0), 2.5, 1e-9);"),
        _test("negative quotient", "functional", "Divides negative numerator", "EXPECT_NEAR(divide(-9.0, 3.0), -3.0, 1e-9);"),
        _test("zero numerator", "edge_case", "Zero divided by nonzero is zero", "EXPECT_NEAR(divide(0.0, 5.0), 0.0, 1e-9);"),
        _test("fractional quotient", "edge_case", "Produces fractional quotient", "EXPECT_NEAR(divide(5.0, 2.0), 2.5, 1e-9);"),
        _test("zero denominator", "invalid", "Zero denominator throws", "EXPECT_THROWS(divide(1.0, 0.0));"),
    ],
    "factorial": [
        _test("zero factorial", "functional", "Zero factorial is one", "EXPECT_EQ(factorial(0), 1);"),
        _test("five factorial", "functional", "Five factorial is 120", "EXPECT_EQ(factorial(5), 120);"),
        _test("one factorial", "edge_case", "One factorial is one", "EXPECT_EQ(factorial(1), 1);"),
        _test("six factorial", "edge_case", "Six factorial is 720", "EXPECT_EQ(factorial(6), 720);"),
        _test("negative input", "invalid", "Negative input throws", "EXPECT_THROWS(factorial(-1));"),
    ],
    "is_prime": [
        _test("prime number", "functional", "Recognizes seven as prime", "EXPECT_TRUE(is_prime(7));"),
        _test("composite number", "functional", "Recognizes ten as composite", "EXPECT_FALSE(is_prime(10));"),
        _test("one is not prime", "edge_case", "One is not prime", "EXPECT_FALSE(is_prime(1));"),
        _test("two is prime", "edge_case", "Two is prime", "EXPECT_TRUE(is_prime(2));"),
        _test("negative is not prime", "invalid", "Negative inputs are not prime", "EXPECT_FALSE(is_prime(-5));"),
    ],
    "clamp": [
        _test("inside bounds", "functional", "Value within bounds is unchanged", "EXPECT_EQ(clamp(5, 1, 10), 5);"),
        _test("below lower", "functional", "Value below lower clamps up", "EXPECT_EQ(clamp(-3, 0, 4), 0);"),
        _test("above upper", "edge_case", "Value above upper clamps down", "EXPECT_EQ(clamp(99, 0, 10), 10);"),
        _test("degenerate bounds", "edge_case", "Equal bounds return the bound", "EXPECT_EQ(clamp(0, 0, 0), 0);"),
        _test("lower above upper", "invalid", "Invalid bounds throw", "EXPECT_THROWS(clamp(5, 10, 1));"),
    ],
    "reverse_string": [
        _test("reverses word", "functional", "Reverses a short word", 'EXPECT_EQ(reverse_string("code"), "edoc");'),
        _test("reverses three letters", "functional", "Reverses abc", 'EXPECT_EQ(reverse_string("abc"), "cba");'),
        _test("empty string", "edge_case", "Empty input is unchanged", 'EXPECT_EQ(reverse_string(""), "");'),
        _test("single character", "edge_case", "Single character is unchanged", 'EXPECT_EQ(reverse_string("a"), "a");'),
        _test("two characters", "invalid", "Two characters swap", 'EXPECT_EQ(reverse_string("ab"), "ba");'),
    ],
    "count_vowels": [
        _test("lowercase vowels", "functional", "Counts vowels in hello", 'EXPECT_EQ(count_vowels("hello"), 2);'),
        _test("uppercase vowels", "functional", "Counts uppercase vowels", 'EXPECT_EQ(count_vowels("AEIOU"), 5);'),
        _test("empty string", "edge_case", "Empty input has zero vowels", 'EXPECT_EQ(count_vowels(""), 0);'),
        _test("no vowels", "edge_case", "Consonants only", 'EXPECT_EQ(count_vowels("rhythm"), 0);'),
        _test("mixed case", "invalid", "Counts mixed-case vowels", 'EXPECT_EQ(count_vowels("aA"), 2);'),
    ],
    "is_palindrome": [
        _test("even palindrome", "functional", "Recognizes abba", 'EXPECT_TRUE(is_palindrome("abba"));'),
        _test("inner mismatch", "functional", "Rejects abca", 'EXPECT_FALSE(is_palindrome("abca"));'),
        _test("empty string", "edge_case", "Empty input is palindrome", 'EXPECT_TRUE(is_palindrome(""));'),
        _test("single character", "edge_case", "One character is palindrome", 'EXPECT_TRUE(is_palindrome("a"));'),
        _test("two distinct characters", "invalid", "ab is not palindrome", 'EXPECT_FALSE(is_palindrome("ab"));'),
    ],
    "trim": [
        _test("both ends", "functional", "Removes leading and trailing spaces", 'EXPECT_EQ(trim("  hello world  "), "hello world");'),
        _test("no whitespace", "functional", "Leaves plain word unchanged", 'EXPECT_EQ(trim("hello"), "hello");'),
        _test("all whitespace", "edge_case", "Whitespace-only becomes empty", 'EXPECT_EQ(trim("   "), "");'),
        _test("empty string", "edge_case", "Empty stays empty", 'EXPECT_EQ(trim(""), "");'),
        _test("tabs and newline", "invalid", "Removes tab and newline edges", 'EXPECT_EQ(trim("\\tkeep\\n"), "keep");'),
    ],
    "starts_with": [
        _test("matching prefix", "functional", "Hello starts with he", 'EXPECT_TRUE(starts_with("hello", "he"));'),
        _test("non prefix", "functional", "Hello does not start with lo", 'EXPECT_FALSE(starts_with("hello", "lo"));'),
        _test("empty prefix", "edge_case", "Empty prefix always matches", 'EXPECT_TRUE(starts_with("hello", ""));'),
        _test("prefix longer than value", "edge_case", "Long prefix does not match", 'EXPECT_FALSE(starts_with("he", "hello"));'),
        _test("full match", "invalid", "Whole value is a prefix", 'EXPECT_TRUE(starts_with("hello", "hello"));'),
    ],
    "is_leap_year": [
        _test("leap year divisible by four", "functional", "Recognizes 2024 as a leap year", "EXPECT_TRUE(is_leap_year(2024));"),
        _test("ordinary year", "functional", "Rejects 2023 as a leap year", "EXPECT_FALSE(is_leap_year(2023));"),
        _test("century year not divisible by 400", "edge_case", "Rejects 1900 as a leap year", "EXPECT_FALSE(is_leap_year(1900));"),
        _test("century year divisible by 400", "edge_case", "Recognizes 2000 as a leap year", "EXPECT_TRUE(is_leap_year(2000));"),
        _test("out of range year", "invalid", "Rejects year zero", "EXPECT_THROWS(is_leap_year(0));"),
    ],
    "days_in_month": [
        _test("january length", "functional", "January has 31 days", "EXPECT_EQ(days_in_month(2023, 1), 31);"),
        _test("april length", "functional", "April has 30 days", "EXPECT_EQ(days_in_month(2023, 4), 30);"),
        _test("leap february", "edge_case", "Leap year February has 29 days", "EXPECT_EQ(days_in_month(2024, 2), 29);"),
        _test("common february", "edge_case", "Ordinary February has 28 days", "EXPECT_EQ(days_in_month(2023, 2), 28);"),
        _test("invalid month", "invalid", "Month 13 is rejected", "EXPECT_THROWS(days_in_month(2023, 13));"),
    ],
    "is_valid_date": [
        _test("valid leap day", "functional", "2024-02-29 is valid", "EXPECT_TRUE(is_valid_date(2024, 2, 29));"),
        _test("invalid leap day", "functional", "2023-02-29 is invalid", "EXPECT_FALSE(is_valid_date(2023, 2, 29));"),
        _test("april thirty first", "edge_case", "April 31 is invalid", "EXPECT_FALSE(is_valid_date(2023, 4, 31));"),
        _test("century leap day", "edge_case", "2000-02-29 is valid", "EXPECT_TRUE(is_valid_date(2000, 2, 29));"),
        _test("invalid month", "invalid", "Month 13 is invalid", "EXPECT_FALSE(is_valid_date(2023, 13, 1));"),
    ],
    "day_of_year": [
        _test("first day", "functional", "January 1 is day 1", "EXPECT_EQ(day_of_year(2023, 1, 1), 1);"),
        _test("last common day", "functional", "December 31 2023 is day 365", "EXPECT_EQ(day_of_year(2023, 12, 31), 365);"),
        _test("leap year march first", "edge_case", "March 1 2024 is day 61", "EXPECT_EQ(day_of_year(2024, 3, 1), 61);"),
        _test("century leap year march first", "edge_case", "March 1 2000 is day 61", "EXPECT_EQ(day_of_year(2000, 3, 1), 61);"),
        _test("invalid date", "invalid", "February 29 2023 is rejected", "EXPECT_THROWS(day_of_year(2023, 2, 29));"),
    ],
    "weekday": [
        _test("leap day weekday", "functional", "2024-02-29 is Thursday", 'EXPECT_EQ(weekday(2024, 2, 29), "Thursday");'),
        _test("new year weekday", "functional", "2023-01-01 is Sunday", 'EXPECT_EQ(weekday(2023, 1, 1), "Sunday");'),
        _test("century leap day weekday", "edge_case", "2000-02-29 is Tuesday", 'EXPECT_EQ(weekday(2000, 2, 29), "Tuesday");'),
        _test("first calendar day", "edge_case", "0001-01-01 is Monday", 'EXPECT_EQ(weekday(1, 1, 1), "Monday");'),
        _test("invalid date", "invalid", "February 29 2023 is rejected", "EXPECT_THROWS(weekday(2023, 2, 29));"),
    ],
    "caesar_cipher": [
        _test("shift mixed text", "functional", "Shifts letters and preserves punctuation", 'EXPECT_EQ(caesar_cipher("Hello, World!", 3), "Khoor, Zruog!");'),
        _test("wrap lowercase", "functional", "Shifts letters past z", 'EXPECT_EQ(caesar_cipher("xyz", 3), "abc");'),
        _test("negative shift", "edge_case", "Negative shift wraps backward", 'EXPECT_EQ(caesar_cipher("abc", -3), "xyz");'),
        _test("full rotation", "edge_case", "Shift by 26 leaves letters unchanged", 'EXPECT_EQ(caesar_cipher("abc", 26), "abc");'),
        _test("preserves non-letters", "invalid", "Digits and punctuation are unchanged", 'EXPECT_EQ(caesar_cipher("a1-b2!", 1), "b1-c2!");'),
    ],
    "run_length_encode": [
        _test("mixed runs", "functional", "Encodes grouped characters", 'EXPECT_EQ(run_length_encode("aaabbc"), "a3b2c1");'),
        _test("single runs", "functional", "Encodes ungrouped characters", 'EXPECT_EQ(run_length_encode("abcd"), "a1b1c1d1");'),
        _test("empty text", "edge_case", "Empty input encodes to empty", 'EXPECT_EQ(run_length_encode(""), "");'),
        _test("long run", "edge_case", "Encodes a longer run count", 'EXPECT_EQ(run_length_encode("zzzzzzzzzzzz"), "z12");'),
        _test("single character", "invalid", "One character encodes with count one", 'EXPECT_EQ(run_length_encode("a"), "a1");'),
    ],
    "hex_encode": [
        _test("ascii text", "functional", "Encodes Hi in lowercase hex", 'EXPECT_EQ(hex_encode("Hi"), "4869");'),
        _test("three letters", "functional", "Encodes abc in lowercase hex", 'EXPECT_EQ(hex_encode("abc"), "616263");'),
        _test("empty text", "edge_case", "Empty input encodes to empty", 'EXPECT_EQ(hex_encode(""), "");'),
        _test("newline byte", "edge_case", "Encodes newline as 0a", 'EXPECT_EQ(hex_encode("\\n"), "0a");'),
        _test("single character", "invalid", "Encodes capital A", 'EXPECT_EQ(hex_encode("A"), "41");'),
    ],
    "fnv1a_hash": [
        _test("empty input", "functional", "Empty string has offset basis hash", 'EXPECT_EQ(fnv1a_hash(""), 2166136261u);'),
        _test("single character", "functional", "Hashes a", 'EXPECT_EQ(fnv1a_hash("a"), 3826002220u);'),
        _test("three characters", "edge_case", "Hashes abc", 'EXPECT_EQ(fnv1a_hash("abc"), 440920331u);'),
        _test("word input", "edge_case", "Hashes hello", 'EXPECT_EQ(fnv1a_hash("hello"), 1335831723u);'),
        _test("mixed case", "invalid", "Hashes Hello", 'EXPECT_EQ(fnv1a_hash("Hello"), 4116459851u);'),
    ],
    "is_valid_parentheses": [
        _test("all bracket types", "functional", "Accepts adjacent bracket pairs", 'EXPECT_TRUE(is_valid_parentheses("()[]{}"));'),
        _test("nested brackets", "functional", "Accepts properly nested brackets", 'EXPECT_TRUE(is_valid_parentheses("({[]})"));'),
        _test("empty text", "edge_case", "Empty input is valid", 'EXPECT_TRUE(is_valid_parentheses(""));'),
        _test("mismatched nesting", "edge_case", "Rejects crossed bracket types", 'EXPECT_FALSE(is_valid_parentheses("([)]"));'),
        _test("non-bracket character", "invalid", "Rejects letters", 'EXPECT_FALSE(is_valid_parentheses("a"));'),
    ],
}

_FAKE_REPAIRS = {
    "compile error probe": "EXPECT_EQ(add(4, 5), 9);",
}


def fake_complete(system: str, user: str) -> str:
    """Deterministic stand-in for the LLM; never performs network access."""
    if user.startswith("Repair this one C++17 function-body test"):
        marker = "Test:\n"
        index = user.rfind(marker)
        parsed: dict = {}
        if index >= 0:
            first_line = user[index + len(marker):].splitlines()[0] if user[index + len(marker):] else ""
            try:
                parsed = json.loads(first_line)
            except json.JSONDecodeError:
                parsed = {}
        name = parsed.get("name")
        if name in _FAKE_REPAIRS:
            return json.dumps(
                {
                    "name": name,
                    "category": parsed.get("category", "invalid"),
                    "intent": parsed.get("intent", "compile repair probe"),
                    "code": _FAKE_REPAIRS[name],
                }
            )
        raise RuntimeError(f"dry-run fake LLM has no canned repair for test {name!r}")
    match = re.search(r"^Target function: ([A-Za-z_]\w*)$", user, re.M)
    function_name = match.group(1) if match else ""
    if function_name not in _FAKE_SUITES:
        raise RuntimeError(
            f"dry-run fake LLM has no canned suite for {function_name or 'unknown function'}"
        )
    return json.dumps({"target_function": function_name, "tests": _FAKE_SUITES[function_name]})


def _utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _git_metadata() -> dict:
    def run(args: list[str]) -> str | None:
        try:
            result = subprocess.run(
                ["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=5
            )
        except (OSError, subprocess.SubprocessError):
            return None
        value = result.stdout.strip()
        return value if result.returncode == 0 and value else None

    return {"branch": run(["branch", "--show-current"]), "head": run(["rev-parse", "--short", "HEAD"])}


def _tool_metadata() -> dict:
    return {
        name: shutil.which(name) is not None
        for name in ("g++", "gcov", "llvm-cov", "cppcheck", "lldb")
    }


def _run_source_variant(
    fixture: str, source: str, header: str, suite: TestSuite
) -> list[str]:
    """Compile and run ``suite`` against a fixture copy in a fresh temp dir."""
    with tempfile.TemporaryDirectory(prefix="ai-test-scoring-") as temp:
        work = Path(temp)
        cpp_path = work / f"{fixture}.cpp"
        header_path = work / f"{fixture}.h"
        header_path.write_text(header, encoding="utf-8")
        cpp_path.write_text(source, encoding="utf-8")
        results = executor.compile_and_run(
            suite,
            [cpp_path],
            [work],
            f"{fixture}.h",
            compile_timeout_s=DEFAULT_TIMEOUTS["compile_timeout_s"],
            run_timeout_s=DEFAULT_TIMEOUTS["run_timeout_s"],
            _trusted_temp_root=work,
        )
    return [result.status for result in results]


def score_seeded_bugs(
    *,
    fixture: str,
    function: str,
    suite: TestSuite | None,
    fixes: tuple[SeededFix, ...] | None = None,
    source: str | None = None,
    header: str | None = None,
    run_variant=None,
) -> dict:
    """Score seeded-bug detection after generation via corrected-variant comparison.

    A seeded bug is caught when at least one generated test passes on the
    corrected variant and fails/crashes/times out on the unmodified fixture.
    ``fixes``/``source``/``header``/``run_variant`` are test seams.
    """
    if fixes is None:
        fixes = SEEDED_FIXES.get(fixture, {}).get(function, ())
    total = len(fixes)
    if total == 0:
        return {"status": "none", "total": 0, "caught": 0, "bugs": []}
    empty_bugs = [
        {"bug_id": fix.bug_id, "caught": False, "catching_tests": []} for fix in fixes
    ]
    if suite is None or not suite.tests:
        return {
            "status": "skipped",
            "total": total,
            "caught": 0,
            "bugs": empty_bugs,
            "detail": "no runnable tests after verification",
        }
    if run_variant is None or source is None or header is None:
        context = fixtures.resolve_function(fixture, function)
        source = context["source"] if source is None else source
        header = context["header"] if header is None else header
        if run_variant is None:
            def run_variant(source_text: str, header_text: str, test_suite: TestSuite) -> list[str]:
                return _run_source_variant(fixture, source_text, header_text, test_suite)

    anchor_errors = [fix for fix in fixes if source.count(fix.old) != 1]
    if anchor_errors:
        bad_ids = {fix.bug_id for fix in anchor_errors}
        bugs = [
            {
                "bug_id": fix.bug_id,
                "caught": False,
                "catching_tests": [],
                **(
                    {"error": "scoring anchor not found exactly once in fixture source"}
                    if fix.bug_id in bad_ids
                    else {}
                ),
            }
            for fix in fixes
        ]
        return {
            "status": "error",
            "total": total,
            "caught": 0,
            "bugs": bugs,
            "detail": "scoring anchor mismatch for: " + ", ".join(sorted(bad_ids)),
        }
    try:
        baseline = run_variant(source, header, suite)
    except Exception as exc:
        return {
            "status": "error",
            "total": total,
            "caught": 0,
            "bugs": empty_bugs,
            "detail": runner.sanitize_error(exc),
        }
    if baseline and all(status == "compile_error" for status in baseline):
        return {
            "status": "error",
            "total": total,
            "caught": 0,
            "bugs": empty_bugs,
            "detail": "baseline suite failed to compile during scoring",
        }

    bugs = []
    caught = 0
    errors = []
    for fix in fixes:
        fixed_source = source.replace(fix.old, fix.new, 1)
        try:
            fixed_statuses = run_variant(fixed_source, header, suite)
        except Exception as exc:
            bugs.append(
                {
                    "bug_id": fix.bug_id,
                    "caught": False,
                    "catching_tests": [],
                    "error": runner.sanitize_error(exc),
                }
            )
            errors.append(f"{fix.bug_id}: {runner.sanitize_error(exc)}")
            continue
        if len(fixed_statuses) != len(suite.tests):
            bugs.append(
                {
                    "bug_id": fix.bug_id,
                    "caught": False,
                    "catching_tests": [],
                    "error": "corrected-variant result count mismatch",
                }
            )
            errors.append(f"{fix.bug_id}: corrected-variant result count mismatch")
            continue
        catching_tests = [
            test.name
            for index, test in enumerate(suite.tests)
            if index < len(baseline)
            and baseline[index] in {"fail", "crash", "timeout"}
            and fixed_statuses[index] == "pass"
        ]
        if catching_tests:
            caught += 1
        bugs.append(
            {
                "bug_id": fix.bug_id,
                "caught": bool(catching_tests),
                "catching_tests": catching_tests,
            }
        )
    result = {"status": "ok" if not errors else "error", "total": total, "caught": caught, "bugs": bugs}
    if errors:
        result["detail"] = "; ".join(errors)
    return result


def _summarize_result(result: dict) -> dict:
    summary = result.get("summary") or {}
    tests = result.get("tests") or []
    status_counts: dict[str, int] = {}
    repair_rounds: dict[str, int] = {}
    rejected_count = 0
    for test in tests:
        status = str(test.get("status", "unknown"))
        status_counts[status] = status_counts.get(status, 0) + 1
        try:
            rounds = int(test.get("repair_rounds") or 0)
        except (TypeError, ValueError):
            rounds = 0
        if rounds > 0:
            repair_rounds[str(test.get("name", "?"))] = rounds
    rejected = result.get("rejected") or []
    rejected_count = len(rejected) if isinstance(rejected, list) else 0
    generated = int(summary.get("tests_generated") or len(tests))
    if rejected_count == 0 and "tests_rejected" in summary:
        rejected_count = int(summary.get("tests_rejected") or 0)
    candidates = max(generated - rejected_count, 0)
    before = int(summary.get("compile_success_before_repair") or 0)
    after = int(summary.get("compile_success_after_repair") or 0)
    coverage = result.get("coverage") or {}
    sanitizers = result.get("sanitizers") or {}
    static = result.get("static") or {}
    return {
        "generated_tests": generated,
        "rejected_tests": rejected_count,
        "compile": {
            "denominator": candidates,
            "first_try_success": before,
            "after_repair_success": after,
            "first_try_rate_pct": round(100.0 * before / candidates, 1) if candidates else None,
            "after_repair_rate_pct": round(100.0 * after / candidates, 1) if candidates else None,
            "repair_rounds_total": sum(repair_rounds.values()),
            "repair_rounds_by_test": repair_rounds,
        },
        "pass_fail": {
            "passed": int(summary.get("passed") or 0),
            "failed": int(summary.get("failed") or 0),
            "executed": int(summary.get("tests_executed") or 0),
            "status_counts": status_counts,
        },
        "verdict": result.get("verdict"),
        "verdict_summary": result.get("verdict_summary", ""),
        "coverage": {
            "status": coverage.get("status"),
            "line_coverage_pct": coverage.get("line_coverage_pct"),
            "branch_coverage_pct": coverage.get("branch_coverage_pct"),
            "uncovered_lines": coverage.get("uncovered_lines"),
            "detail": coverage.get("detail", ""),
        },
        "sanitizers": {
            "status": sanitizers.get("status"),
            "finding_count": len(sanitizers.get("findings") or []),
            "detail": sanitizers.get("detail", ""),
        },
        "static": {
            "status": static.get("status"),
            "finding_count": len(static.get("findings") or []),
            "detail": static.get("detail", ""),
        },
    }


def run_target(
    store: job_store.JobStore,
    fixture: str,
    function: str,
    *,
    mode: str,
    complete,
    date: str,
    model: str,
    temperature: float | None,
) -> dict:
    """Run verification + mutation + seeded-bug scoring for one function."""
    started = time.perf_counter()
    job = store.create_job(
        fixture, function, {"coverage": True, "sanitizers": True, "static": True}
    )
    verification_error = None
    verification_started = time.perf_counter()
    try:
        if complete is None:
            runner.execute_job(job["id"], store=store)
        else:
            runner.execute_job(job["id"], complete=complete, store=store)
    except Exception as exc:
        verification_error = runner.sanitize_error(exc)
    verification_s = time.perf_counter() - verification_started
    finished = store.get_job(job["id"]) or {}
    succeeded = finished.get("status") == "succeeded" and isinstance(finished.get("result"), dict)
    result = finished.get("result") if succeeded else None
    error = None if succeeded else (finished.get("error") or verification_error or "verification job failed")

    summary = _summarize_result(result) if succeeded else {
        "generated_tests": 0,
        "rejected_tests": 0,
        "compile": {
            "denominator": 0,
            "first_try_success": 0,
            "after_repair_success": 0,
            "first_try_rate_pct": None,
            "after_repair_rate_pct": None,
            "repair_rounds_total": 0,
            "repair_rounds_by_test": {},
        },
        "pass_fail": {"passed": 0, "failed": 0, "executed": 0, "status_counts": {}},
        "verdict": None,
        "verdict_summary": "",
        "coverage": {"status": None, "line_coverage_pct": None, "branch_coverage_pct": None, "uncovered_lines": None, "detail": ""},
        "sanitizers": {"status": None, "finding_count": 0, "detail": ""},
        "static": {"status": None, "finding_count": 0, "detail": ""},
    }

    suite = None
    suite_error = None
    if succeeded:
        try:
            suite = mutation._extract_runnable_suite(finished)
        except ValueError as exc:
            suite_error = runner.scrub_text(str(exc), limit=500)

    baseline_failing = sum(
        summary["pass_fail"]["status_counts"].get(status, 0)
        for status in ("fail", "crash", "timeout")
    )

    mutation_row: dict = {
        "status": "skipped",
        "detail": None,
        "total_mutants": None,
        "killed": None,
        "survived": None,
        "timeout": None,
        "compile_error": None,
        "mutation_score_pct": None,
        "survivors": [],
        "baseline_failing_tests": baseline_failing,
    }
    mutation_result = None
    mutation_started = time.perf_counter()
    if not succeeded:
        mutation_row["detail"] = "verification run did not succeed"
    elif suite is None:
        mutation_row["detail"] = suite_error or "no runnable tests with stored test code"
    else:
        try:
            mutation_result = mutation.execute_mutation_suite(
                fixture=fixture,
                function=function,
                suite=suite,
                compile_timeout_s=DEFAULT_TIMEOUTS["compile_timeout_s"],
                run_timeout_s=DEFAULT_TIMEOUTS["run_timeout_s"],
            )
            mutation_row = {
                "status": "ok",
                "detail": None,
                "total_mutants": mutation_result.get("total_mutants"),
                "killed": mutation_result.get("killed"),
                "survived": mutation_result.get("survived"),
                "timeout": mutation_result.get("timeout"),
                "compile_error": mutation_result.get("compile_error"),
                "mutation_score_pct": mutation_result.get("mutation_score_pct"),
                "survivors": mutation_result.get("survivors") or [],
                "baseline_failing_tests": baseline_failing,
            }
        except Exception as exc:
            mutation_row["status"] = "error"
            mutation_row["detail"] = runner.sanitize_error(exc)
    mutation_s = time.perf_counter() - mutation_started
    if baseline_failing > 0 and mutation_row["status"] == "ok":
        mutation_row["baseline_failure_caveat"] = (
            "Suite already fails on the unmutated fixture; mutation kills may "
            "include pre-existing failures rather than mutant-specific detection."
        )

    seeded_started = time.perf_counter()
    seeded = score_seeded_bugs(fixture=fixture, function=function, suite=suite)
    seeded_s = time.perf_counter() - seeded_started
    total_s = time.perf_counter() - started

    return {
        "fixture": fixture,
        "function": function,
        "status": "succeeded" if succeeded else "failed",
        "error": error,
        "model": model,
        "temperature": temperature,
        "date": date,
        "api_cost": "not measured",
        **summary,
        "runtime_s": {
            "total": round(total_s, 3),
            "verification": round(verification_s, 3),
            "mutation": round(mutation_s, 3),
            "seeded_scoring": round(seeded_s, 3),
        },
        "mutation": mutation_row,
        "seeded_bugs": seeded,
        "raw": {
            "job_status": finished.get("status"),
            "job_error": finished.get("error"),
            "verification_result": result,
            "mutation_result": mutation_result,
        },
    }


def _markdown_cell(value: object) -> str:
    if value is None:
        return "—"
    text = str(value).replace("|", "\\|")
    return re.sub(r"\s+", " ", text).strip() or "—"


def _md_pct(value: object) -> str:
    if value is None:
        return "unavailable"
    return f"{float(value):.1f}%"


def _md_compile(compile_info: dict) -> tuple[str, str]:
    denominator = int(compile_info.get("denominator") or 0)
    first = int(compile_info.get("first_try_success") or 0)
    after = int(compile_info.get("after_repair_success") or 0)
    if denominator == 0:
        return "0/0", "0/0"
    return (
        f"{first}/{denominator} ({compile_info.get('first_try_rate_pct')}%)",
        f"{after}/{denominator} ({compile_info.get('after_repair_rate_pct')}%)",
    )


def render_markdown(document: dict, json_filename: str | None = None) -> str:
    mode = document.get("mode", "dry-run")
    dry_run = bool(document.get("dry_run"))
    llm = document.get("llm") or {}
    lines = ["# AI Testing Studio Benchmark Results", ""]
    if dry_run:
        lines.extend(
            [
                "> **DRY RUN — FAKE LLM OUTPUT. NOT BENCHMARK RESULTS.**",
                "> Rows below use a deterministic fake completion function and never call an LLM.",
                "> Dry-run numbers are tooling proof only and are kept out of headline benchmark numbers.",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "> Live run using the production Groq completion path. Failures are included;",
                "> one run per function (n=1) is a sample, not a guarantee.",
                "",
            ]
        )
    lines.extend(
        [
            f"- **Mode:** {mode}",
            f"- **Model:** {llm.get('model')}",
            f"- **Temperature:** {llm.get('temperature')}",
            f"- **Reasoning effort / completion cap:** {llm.get('reasoning_effort')} / {llm.get('max_completion_tokens')}",
            f"- **Date (UTC):** {document.get('date')}",
            f"- **Generated at:** {document.get('generated_at')}",
            f"- **Branch / HEAD:** {document.get('git', {}).get('branch')} / {document.get('git', {}).get('head')}",
            f"- **Tools:** {json.dumps(document.get('tools', {}), sort_keys=True)}",
            "- **Samples per function:** 1 (n=1); no function was rerun or cherry-picked.",
            "- **Cost per run:** not measured (the production completion wrapper does not expose API usage data).",
            "",
        ]
    )
    if dry_run:
        lines.extend(
            [
                "Note: raw `verification_result.model` inside the JSON is the environment's",
                "configured default recorded by the production runner; no LLM was called in dry-run mode.",
                "",
            ]
        )
    headers = [
        "Fixture::Function",
        "Gen",
        "Compile 1st",
        "After repair",
        "Repair rounds",
        "Pass/Fail",
        "Verdict",
        "Line %",
        "Branch %",
        "Mutants K/S/T/CE",
        "Mut score",
        "Seeded",
        "Total s",
        "Model",
        "Temp",
        "Date",
    ]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    rows = document.get("results") or []
    for row in rows:
        if row.get("status") != "succeeded":
            cells = [
                f"{row.get('fixture')}::{row.get('function')}",
                "—", "—", "—", "—", "—", f"FAILED ({row.get('status')})", "—", "—",
                "—", "—", "—", f"{row.get('runtime_s', {}).get('total')}",
                row.get("model"), row.get("temperature"), row.get("date"),
            ]
            lines.append("| " + " | ".join(_markdown_cell(cell) for cell in cells) + " |")
            continue
        first, after = _md_compile(row.get("compile") or {})
        pass_fail = row.get("pass_fail") or {}
        coverage = row.get("coverage") or {}
        mutation_row = row.get("mutation") or {}
        seeded = row.get("seeded_bugs") or {}
        if mutation_row.get("status") == "ok":
            mutants = "/".join(
                str(mutation_row.get(key))
                for key in ("killed", "survived", "timeout", "compile_error")
            )
            mutation_score = _md_pct(mutation_row.get("mutation_score_pct")) if mutation_row.get("mutation_score_pct") is not None else "n/a"
        else:
            mutants = str(mutation_row.get("status") or "skipped")
            mutation_score = "—"
        if seeded.get("status") == "none":
            seeded_text = "none"
        elif seeded.get("status") == "skipped":
            seeded_text = "skipped"
        else:
            seeded_text = f"{seeded.get('caught', 0)}/{seeded.get('total', 0)}"
            if seeded.get("status") == "error":
                seeded_text += " (error)"
        cells = [
            f"{row.get('fixture')}::{row.get('function')}",
            row.get("generated_tests"),
            first,
            after,
            (row.get("compile") or {}).get("repair_rounds_total"),
            f"{pass_fail.get('passed', 0)}/{pass_fail.get('failed', 0)}",
            row.get("verdict"),
            _md_pct(coverage.get("line_coverage_pct")),
            _md_pct(coverage.get("branch_coverage_pct")),
            mutants,
            mutation_score,
            seeded_text,
            row.get("runtime_s", {}).get("total"),
            row.get("model"),
            row.get("temperature"),
            row.get("date"),
        ]
        lines.append("| " + " | ".join(_markdown_cell(cell) for cell in cells) + " |")

    notes: list[str] = []
    for row in rows:
        name = f"{row.get('fixture')}::{row.get('function')}"
        if row.get("status") != "succeeded":
            notes.append(f"- **{name}** — verification failed: {row.get('error')}")
            continue
        row_notes: list[str] = []
        if row.get("verdict") != "passed":
            counts = (row.get("pass_fail") or {}).get("status_counts") or {}
            counts_text = ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))
            row_notes.append(
                f"verdict={row.get('verdict')}: {row.get('verdict_summary')} "
                f"(statuses: {counts_text or 'none'})"
            )
        coverage = row.get("coverage") or {}
        if coverage.get("status") not in ("ok", None):
            row_notes.append(f"coverage={coverage.get('status')}: {coverage.get('detail')}")
        sanitizers = row.get("sanitizers") or {}
        if sanitizers.get("finding_count"):
            row_notes.append(
                f"sanitizer findings={sanitizers.get('finding_count')}: {sanitizers.get('detail')}"
            )
        elif sanitizers.get("status") not in ("ok", "clean", None):
            row_notes.append(f"sanitizers={sanitizers.get('status')}: {sanitizers.get('detail')}")
        static = row.get("static") or {}
        if static.get("status") != "ok":
            row_notes.append(f"static={static.get('status')}: {static.get('detail')}")
        mutation_row = row.get("mutation") or {}
        if mutation_row.get("status") != "ok":
            row_notes.append(
                f"mutation={mutation_row.get('status')}: {mutation_row.get('detail')}"
            )
        elif mutation_row.get("baseline_failure_caveat"):
            row_notes.append(f"mutation caveat: {mutation_row['baseline_failure_caveat']}")
        seeded = row.get("seeded_bugs") or {}
        if seeded.get("status") == "error":
            row_notes.append(f"seeded scoring error: {seeded.get('detail')}")
        if row_notes:
            notes.append(f"- **{name}** — " + "; ".join(row_notes))

    lines.extend(["", "## Per-function notes", ""])
    if notes:
        lines.extend(notes)
    else:
        lines.append("- No failed verdicts, coverage gaps, sanitizer findings, or scoring errors.")
    lines.append("")
    if json_filename:
        lines.append(f"Raw machine-readable output: `{json_filename}` (every table value is derived from it).")
        lines.append("")
    return "\n".join(lines)


def run_benchmark(*, mode: str) -> dict:
    if mode not in {"live", "dry-run"}:
        raise ValueError("mode must be 'live' or 'dry-run'")
    if mode == "live":
        load_dotenv(ROOT / ".env")
        if not os.getenv("GROQ_API_KEY"):
            raise RuntimeError("GROQ_API_KEY is not set (key present: False); live benchmark not started")
        complete = None  # production runner.get_complete_fn()
        model = get_groq_model()
        temperature = COMPLETION_TEMPERATURE
        llm = {
            "called": True,
            "provider": "groq",
            "model": model,
            "temperature": temperature,
            "reasoning_effort": COMPLETION_REASONING_EFFORT,
            "max_completion_tokens": COMPLETION_MAX_TOKENS,
        }
    else:
        complete = fake_complete
        model = "fake-deterministic (no LLM; dry-run only)"
        temperature = None
        llm = {
            "called": False,
            "provider": "none (deterministic fake completion)",
            "model": model,
            "temperature": None,
            "reasoning_effort": None,
            "max_completion_tokens": None,
        }
    now = _utc_now()
    date = now[:10]
    targets = [
        (item["name"], function_name)
        for item in fixtures.list_fixtures()
        for function_name in item["functions"]
    ]
    results: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="ai-test-benchmark-") as temp:
        store = job_store.JobStore(Path(temp) / "benchmark.db")
        for fixture_name, function_name in targets:
            results.append(
                run_target(
                    store,
                    fixture_name,
                    function_name,
                    mode=mode,
                    complete=complete,
                    date=date,
                    model=model,
                    temperature=temperature,
                )
            )
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "dry_run": mode == "dry-run",
        "generated_at": now,
        "date": date,
        "samples_per_function": 1,
        "failed_runs_included": True,
        "cherry_picked": False,
        "cost": "not measured",
        "llm": llm,
        "git": _git_metadata(),
        "tools": _tool_metadata(),
        "targets": [{"fixture": fixture, "function": function} for fixture, function in targets],
        "results": results,
    }


def write_outputs(document: dict, *, output_dir: str | Path | None = None) -> tuple[Path, Path]:
    root = Path(output_dir) if output_dir is not None else RESULTS_ROOT
    if not root.is_absolute():
        root = (Path.cwd() / root).resolve()
    if document.get("dry_run"):
        root = root / "dry-run"
        stem = f"benchmark-dry-run-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
    else:
        stem = f"benchmark-live-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / f"{stem}.json"
    md_path = root / f"{stem}.md"
    document = {**document, "result_files": {"json": str(json_path.relative_to(ROOT)) if json_path.is_relative_to(ROOT) else json_path.name, "markdown": str(md_path.relative_to(ROOT)) if md_path.is_relative_to(ROOT) else md_path.name}}
    json_path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(document, json_path.name), encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--mode",
        choices=("dry-run", "live"),
        default="dry-run",
        help="dry-run uses a fake deterministic LLM and writes under benchmarks/results/dry-run/; live calls Groq",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Optional results directory (defaults to benchmarks/results, with dry-run under dry-run/)",
    )
    args = parser.parse_args(argv)
    try:
        if args.mode == "live":
            load_dotenv(ROOT / ".env")
            if not os.getenv("GROQ_API_KEY"):
                print(
                    "Live benchmark requires GROQ_API_KEY in the environment or .env (key present: False).",
                    file=sys.stderr,
                )
                return 2
        document = run_benchmark(mode=args.mode)
        json_path, md_path = write_outputs(document, output_dir=args.output_dir)
    except Exception as exc:
        print(f"Benchmark failed: {runner.sanitize_error(exc)}", file=sys.stderr)
        return 2
    print(f"Benchmark completed: {len(document['results'])} functions (mode={document['mode']})")
    if document["dry_run"]:
        print("DRY RUN — deterministic fake LLM; NOT benchmark results.")
    print(f"JSON: {json_path}")
    print(f"Markdown: {md_path}")
    failed = sum(1 for row in document["results"] if row.get("status") != "succeeded")
    if failed:
        print(f"Warning: {failed} function(s) failed verification generation/execution and remain in the results.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
