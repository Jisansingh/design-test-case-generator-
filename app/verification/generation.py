"""Strict JSON-based C++ test generation for the trusted-fixture spike."""

import json
import re
from typing import Callable

from pydantic import ValidationError

from app.schemas_verification import GeneratedTest, TestSuite

CompleteFn = Callable[[str, str], str]


class GenerationError(ValueError):
    """Raised when model output cannot be validated; preserves raw output."""

    def __init__(self, message: str, raw_output: str):
        super().__init__(message)
        self.raw_output = raw_output


# This is a deliberately narrow text screen for the local spike, not a sandbox.
# Native test bodies remain untrusted executable code; Docker isolation is still
# required before accepting uploaded code or exposing execution through an API.
_UNSAFE_BODY_PATTERNS = (
    re.compile(r"#\s*include", re.IGNORECASE),
    re.compile(r"\bmain\s*\(", re.IGNORECASE),
    re.compile(r"\bsystem\s*\(", re.IGNORECASE),
    re.compile(r"\bpopen\b", re.IGNORECASE),
    re.compile(r"\bexec\w*\b", re.IGNORECASE),
    re.compile(r"\bfork\b", re.IGNORECASE),
    re.compile(r"\bsocket\b", re.IGNORECASE),
    re.compile(r"\b(?:fstream|ofstream|ifstream)\b", re.IGNORECASE),
    re.compile(r"\bfilesystem\b", re.IGNORECASE),
    re.compile(r"\bremove\s*\(", re.IGNORECASE),
    re.compile(r"\bgetenv\s*\(", re.IGNORECASE),
    re.compile(r"\basm\b", re.IGNORECASE),
    re.compile(r"__builtin", re.IGNORECASE),
)


def screen_test_body(code: str) -> str | None:
    """Return a rejection reason if the spike safeguard finds a blocked token."""
    for pattern in _UNSAFE_BODY_PATTERNS:
        if pattern.search(code):
            return f"rejected by generated-code safety screen ({pattern.pattern})"
    return None


_ASSERTION_PATTERN = re.compile(r"\bEXPECT_(?:TRUE|FALSE|EQ|NEAR|THROWS)\s*\(")
_CPP_COMMENT_PATTERN = re.compile(
    r'(?:u8|u|U|L)?R"(?P<raw_delim>[^ ()\\\t\r\n]{0,16})\(.*?\)(?P=raw_delim)"'
    r'|(?:u8|u|U|L)?"(?:\\.|[^"\\])*"'
    r"|(?:u|U|L)?'(?:\\.|[^'\\])*'"
    r"|//[^\n]*|/\*.*?\*/",
    re.DOTALL,
)


def vacuous_test_reason(code: str) -> str | None:
    """Reject bodies with no assertion macro after removing C++ comments/literals."""
    sanitized = _CPP_COMMENT_PATTERN.sub(
        lambda match: " ",
        code,
    )
    if not _ASSERTION_PATTERN.search(sanitized):
        return "rejected as vacuous: no EXPECT_* assertion"
    return None


def test_rejection_reason(code: str) -> str | None:
    """Return a pre-execution rejection reason for unsafe or vacuous test code."""
    return screen_test_body(code) or vacuous_test_reason(code)


_SYSTEM_PROMPT = """You are a careful C++17 QA engineer writing tests for one function.
Return only a JSON object matching this exact shape:
{"target_function":"name","tests":[{"name":"short unique name","category":"functional|edge_case|invalid","intent":"what is verified","code":"C++ statements"}]}
Write 5 to 8 tests spanning functional, edge_case, and invalid categories.
Each code value is a function body only: statements that call the target function.
Use only EXPECT_TRUE(cond), EXPECT_FALSE(cond), EXPECT_EQ(a, b),
EXPECT_NEAR(a, b, eps), and EXPECT_THROWS(expr). Include at least one EXPECT_*
assertion per test. Cover ordinary behavior and adversarial inputs: boundary values,
empty, singleton, and in-range large values within the function's defined input
domain; for strings vary case, whitespace, and punctuation where relevant. Never
expect or test undefined behavior (including signed integer overflow/wraparound);
choose inputs whose expected results are mathematically defined in C++17. Do not
include headers, a main function, declarations of test functions, markdown, or
prose. Return valid strict JSON only."""


def _json_object(raw: str) -> dict:
    if not isinstance(raw, str):
        raise ValueError("completion must return text")
    text = raw.strip()
    # Strip a single optional Markdown fence, retaining any surrounding text for
    # the outer-object extraction below.
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object found")
    depth = 0
    quoted = escaped = False
    end = -1
    for index in range(start, len(text)):
        char = text[index]
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                end = index + 1
                break
    if end < 0:
        raise ValueError("incomplete JSON object")
    result = json.loads(text[start:end])
    if not isinstance(result, dict):
        raise ValueError("root JSON value must be an object")
    return result


def _validated_suite(raw: str, expected_function: str) -> TestSuite:
    data = _json_object(raw)
    # Models commonly vary separators/case in category labels. Canonicalize
    # those spelling variants before strict schema validation; unknown labels
    # still fail the Literal contract.
    if isinstance(data.get("tests"), list):
        for test in data["tests"]:
            if isinstance(test, dict) and isinstance(test.get("category"), str):
                test["category"] = _normalize_category(test["category"])
    suite = TestSuite.model_validate(data)
    if suite.target_function != expected_function:
        raise ValueError(f"target_function must be {expected_function!r}")
    if len(suite.tests) < 5 or len(suite.tests) > 8:
        raise ValueError("suite must contain 5 to 8 tests")
    categories = {test.category for test in suite.tests}
    if not {"functional", "edge_case", "invalid"}.issubset(categories):
        raise ValueError("suite must cover functional, edge_case, and invalid")
    return suite


def _normalize_category(category: str) -> str:
    normalized = re.sub(r"[\s-]+", "_", category.strip().lower())
    normalized = re.sub(r"_+", "_", normalized)
    aliases = {
        "functional_test": "functional",
        "functional_tests": "functional",
        "functional_testing": "functional",
        "invalid_input": "invalid",
        "invalid_test": "invalid",
        "invalid_tests": "invalid",
    }
    return aliases.get(normalized, normalized)


def _complete_validated(complete, system: str, user: str, function_name: str) -> TestSuite:
    raw = ""
    errors = []
    last_error = None
    for attempt in range(1, 4):
        attempt_prompt = user
        if errors:
            attempt_prompt += (
                "\nYour previous generated suite failed validation. Fix the specific "
                f"validation error(s) below and return the complete JSON object again (attempt {attempt} of 3):\n"
                + "\n".join(f"Attempt {index}: {error}" for index, error in enumerate(errors, start=1))
            )
        try:
            raw = complete(system, attempt_prompt)
            return _validated_suite(raw, function_name)
        except (ValueError, TypeError, ValidationError, json.JSONDecodeError) as exc:
            error = str(exc)
            errors.append(error)
            last_error = exc
    summary = " | ".join(
        f"attempt {index}: {error}" for index, error in enumerate(errors, start=1)
    )
    raise GenerationError(
        f"invalid generated suite after {len(errors)} attempts: {summary}", raw
    ) from last_error


def generate_suite(complete, *, function_name, signature, function_source, header_context) -> TestSuite:
    user = (
        f"Target function: {function_name}\nSignature: {signature}\n"
        f"Function source:\n{function_source}\n\nRelevant header context:\n{header_context}"
    )
    return _complete_validated(complete, _SYSTEM_PROMPT, user, function_name)


def repair_test(complete, *, test: GeneratedTest, error: str, signature, header_context) -> GeneratedTest:
    user = (
        f"Repair this one C++17 function-body test. Keep its behavior and return only a JSON object "
        f"with name, category, intent, code.\nSignature: {signature}\nHeader context:\n{header_context}\n"
        f"Compiler error:\n{error[:4000]}\nTest:\n{test.model_dump_json()}"
    )
    raw = ""
    try:
        raw = complete(_SYSTEM_PROMPT, user)
        data = _json_object(raw)
        repaired = GeneratedTest.model_validate(data)
        if repaired.name != test.name or repaired.category != test.category:
            raise ValueError("repair must preserve the test name and category")
        return repaired
    except (ValueError, TypeError, ValidationError, json.JSONDecodeError) as exc:
        validation_error = str(exc)
    try:
        raw = complete(_SYSTEM_PROMPT, user + "\nCorrect this validation error: " + validation_error)
        data = _json_object(raw)
        repaired = GeneratedTest.model_validate(data)
        if repaired.name != test.name or repaired.category != test.category:
            raise ValueError("repair must preserve the test name and category")
        return repaired
    except (ValueError, TypeError, ValidationError, json.JSONDecodeError) as exc:
        raise GenerationError(f"invalid repaired test after one retry: {exc}", raw) from exc
