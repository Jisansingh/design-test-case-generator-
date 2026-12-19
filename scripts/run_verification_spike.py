#!/usr/bin/env python3
"""Generate and execute C++ tests against checked-in trusted fixtures only.

The generated-code screen is a spike safeguard, not a sandbox. This script
executes native code on the host; uploaded or untrusted source requires Docker.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.schemas_verification import GeneratedTest, TestSuite
from app.config import get_groq_model
from app.verification.executor import compile_and_run
from app.verification.generation import GenerationError, generate_suite, repair_test, screen_test_body

FIXTURE_ROOT = (ROOT / "benchmarks" / "fixtures").resolve()


def _extract_function(source: str, function_name: str) -> str:
    match = re.search(r"\b" + re.escape(function_name) + r"\s*\([^;{}]*\)\s*\{", source)
    if not match:
        raise ValueError(f"function {function_name!r} was not found in fixture source")
    opening = source.find("{", match.start())
    depth = 0
    for index in range(opening, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[match.start():index + 1]
    raise ValueError(f"function {function_name!r} has unbalanced braces")


def _fixture_context(fixture: str, function_name: str):
    if fixture not in {"calculator", "string_utils"}:
        raise ValueError("fixture must be calculator or string_utils")
    folder = (FIXTURE_ROOT / fixture).resolve(strict=True)
    if not folder.is_relative_to(FIXTURE_ROOT) or not folder.is_dir():
        raise ValueError("fixture path is outside the trusted fixture directory")
    source_path, header_path = folder / f"{fixture}.cpp", folder / f"{fixture}.h"
    source = source_path.read_text(encoding="utf-8")
    header = header_path.read_text(encoding="utf-8")
    function_source = _extract_function(source, function_name)
    # Extract through the opening brace, then remove it to preserve a useful signature.
    signature = function_source[:function_source.find("{")].strip()
    return source_path, header_path, function_source, signature, header


def _dry_suite(function_name: str) -> TestSuite:
    if function_name == "add":
        cases = [
            ("positive values", "functional", "Adds positive integers", "EXPECT_EQ(add(2, 3), 5);"),
            ("negative values", "functional", "Adds negative integers", "EXPECT_EQ(add(-2, -3), -5);"),
            ("zero boundary", "edge_case", "Zero is an additive identity", "EXPECT_EQ(add(0, 8), 8);"),
            ("mixed signs", "edge_case", "Opposite values cancel", "EXPECT_EQ(add(-7, 7), 0);"),
            ("wrong expectation negative control", "invalid", "Confirms a deliberately incorrect expectation is reported as failure", "EXPECT_EQ(add(2, 3), 6);"),
        ]
    elif function_name == "is_palindrome":
        cases = [
            ("single character", "functional", "One character is a palindrome", 'EXPECT_TRUE(is_palindrome("a"));'),
            ("even palindrome", "functional", "Recognizes an even palindrome", 'EXPECT_TRUE(is_palindrome("abba"));'),
            ("empty input", "edge_case", "Empty input is a palindrome", 'EXPECT_TRUE(is_palindrome(""));'),
            ("non palindrome", "edge_case", "Rejects a simple non palindrome", 'EXPECT_TRUE(!is_palindrome("ab"));'),
            ("unequal inner pair", "invalid", "Rejects unequal middle characters", 'EXPECT_TRUE(!is_palindrome("abca"));'),
        ]
    else:
        raise ValueError("dry-run supports calculator::add and string_utils::is_palindrome")
    return TestSuite(target_function=function_name, tests=[
        GeneratedTest(name=name, category=category, intent=intent, code=code)
        for name, category, intent, code in cases
    ])


def _groq_complete():
    load_dotenv(ROOT / ".env")
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set; use --dry-run or configure it locally")
    from groq import Groq
    client = Groq(api_key=api_key)

    def complete(system: str, user: str) -> str:
        response = client.chat.completions.create(
            model=get_groq_model(),
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.2,
            reasoning_effort="low",
            max_completion_tokens=8192,
        )
        return response.choices[0].message.content or ""
    return complete


def _repair_demo_complete(system: str, user: str) -> str:
    if "Compiler error:" in user:
        return json.dumps({
            "name": "positive values", "category": "functional",
            "intent": "Adds positive integers", "code": "EXPECT_EQ(add(2, 3), 5);",
        })
    return "{}"


def _run(args) -> int:
    source_path, header_path, function_source, signature, header = _fixture_context(args.fixture, args.function)
    if args.dry_run:
        complete = lambda system, user: json.dumps(_dry_suite(args.function).model_dump())
        suite = generate_suite(complete, function_name=args.function, signature=signature,
                              function_source=function_source, header_context=header)
    elif args.repair_demo:
        complete = _repair_demo_complete
        suite = _dry_suite(args.function)
        suite.tests[0].code = "this is not valid C++;"
    else:
        complete = _groq_complete()
        suite = generate_suite(complete, function_name=args.function, signature=signature,
                              function_source=function_source, header_context=header)

    print(f"Fixture: {args.fixture}::{args.function}")
    print(f"Generated tests: {len(suite.tests)}")
    print("Generated test bodies:")
    for test in suite.tests:
        print(f"--- {test.name} [{test.category}] ---\n{test.code}")

    rejected = {}
    candidates = []
    for test in suite.tests:
        reason = screen_test_body(test.code)
        if reason:
            rejected[test.name] = reason
        else:
            candidates.append(test)
    print(f"Safety-screen rejections: {len(rejected)}")
    for name, reason in rejected.items():
        print(f"  REJECTED {name}: {reason}")

    results, rounds_used = {}, {}
    compile_success_before = 0
    for original in candidates:
        current = original
        rounds = 0
        while True:
            one = TestSuite(target_function=suite.target_function, tests=[current])
            result = compile_and_run(one, [source_path], [header_path.parent], header_path.name)[0]
            if rounds == 0 and result.status != "compile_error":
                compile_success_before += 1
            if result.status != "compile_error":
                results[original.name] = result
                rounds_used[original.name] = rounds
                break
            if rounds >= 3:
                results[original.name] = result.model_copy(update={"message": "unrepaired after 3 rounds: " + result.message[:1000]})
                rounds_used[original.name] = rounds
                break
            try:
                fixed = repair_test(complete, test=current, error=result.message,
                                    signature=signature, header_context=header)
                reason = screen_test_body(fixed.code)
                if reason:
                    results[original.name] = result.model_copy(update={"message": reason})
                    rounds_used[original.name] = rounds + 1
                    break
                current = fixed
                rounds += 1
            except GenerationError:
                rounds += 1
                if rounds >= 3:
                    results[original.name] = result.model_copy(update={"message": "unrepaired after 3 rounds"})
                    rounds_used[original.name] = rounds
                    break
    compile_success_after = sum(result.status != "compile_error" for result in results.values())
    if not args.repair_demo:
        print(f"Compile-success before repair: {compile_success_before}/{len(candidates)}")
        print(f"Compile-success after repair: {compile_success_after}/{len(candidates)}")
    else:
        print("Repair demonstration: fake completion returned a valid test body for the broken test.")
    print("Results:")
    for test in suite.tests:
        if test.name in rejected:
            print(f"  {test.name}: rejected (not compiled or run)")
        else:
            result = results[test.name]
            print(f"  {test.name}: {result.status}; repair rounds={rounds_used[test.name]}" +
                  (f"; {result.message}" if result.status not in {"pass", "fail"} else ""))
    passed = sum(result.status == "pass" for result in results.values())
    failed = sum(result.status == "fail" for result in results.values())
    print(f"Summary: passed={passed}, failed={failed}, safety_rejected={len(rejected)}")
    if not args.dry_run and not args.repair_demo:
        print("Groq completion used temperature=0.2; API key was not printed.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", choices=["calculator", "string_utils"], required=True)
    parser.add_argument("--function", required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--repair-demo", action="store_true")
    args = parser.parse_args()
    try:
        return _run(args)
    except GenerationError as exc:
        print(f"Generation failed after retry: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        message = str(exc)
        key = os.getenv("GROQ_API_KEY")
        if key:
            message = message.replace(key, "[redacted]")
        print(f"Spike blocked: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
