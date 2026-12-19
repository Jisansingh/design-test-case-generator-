import json

import pytest

from app.verification.generation import GenerationError, generate_suite, screen_test_body


def valid_payload(code="EXPECT_EQ(add(2, 3), 5);"):
    return {
        "target_function": "add",
        "tests": [
            {"name": "adds positive integers", "category": "functional", "intent": "Check ordinary addition", "code": code},
            {"name": "adds negative integers", "category": "functional", "intent": "Check negative inputs", "code": "EXPECT_EQ(add(-2, -3), -5);"},
            {"name": "adds zero", "category": "functional", "intent": "Check zero input", "code": "EXPECT_EQ(add(0, 8), 8);"},
            {"name": "commutative values", "category": "edge_case", "intent": "Check operand order", "code": "EXPECT_EQ(add(3, 9), add(9, 3));"},
            {"name": "near boundary", "category": "edge_case", "intent": "Check large ordinary values", "code": "EXPECT_EQ(add(1000, 1), 1001);"},
            {"name": "integer overflow boundary", "category": "invalid", "intent": "Check documented unsupported overflow is avoided", "code": "EXPECT_EQ(add(1, 2), 3);"},
        ],
    }


def fake_complete(*responses):
    calls = iter(responses)
    return lambda system, user: next(calls)


def generate(complete):
    return generate_suite(
        complete,
        function_name="add",
        signature="int add(int a, int b)",
        function_source="int add(int a, int b) { return a + b; }",
        header_context="int add(int a, int b);",
    )


def test_parses_strict_json_into_suite():
    suite = generate(fake_complete(json.dumps(valid_payload())))
    assert suite.target_function == "add"
    assert suite.tests[0].name == "adds positive integers"
    assert suite.tests[0].code == "EXPECT_EQ(add(2, 3), 5);"


def test_strips_json_code_fence():
    text = "```json\n" + json.dumps(valid_payload()) + "\n```"
    assert generate(fake_complete(text)).tests[0].category == "functional"


def test_retries_invalid_output_once_with_validation_error():
    seen = []

    def complete(system, user):
        seen.append(user)
        return "not json" if len(seen) == 1 else json.dumps(valid_payload())

    assert generate(complete).tests[0].name == "adds positive integers"
    assert len(seen) == 2
    assert "error" in seen[1].lower() or "invalid" in seen[1].lower()


def test_raises_generation_error_after_one_retry():
    with pytest.raises(GenerationError):
        generate(fake_complete("bad", "still bad"))


@pytest.mark.parametrize("unsafe", [
    "#include <cstdlib>", "main()", "system(\"x\")", "popen(", "exec(",
    "fork(", "socket(", "std::fstream", "std::ofstream", "std::ifstream",
    "std::filesystem", "remove(\"x\")", "getenv(\"X\")", "asm(\"x\")",
    "__builtin_trap()",
])
def test_rejects_unsafe_test_body(unsafe):
    assert screen_test_body(unsafe) is not None


def test_generation_retains_individual_test_for_script_level_screening():
    body = "system(\"echo unsafe\");"
    suite = generate(fake_complete(json.dumps(valid_payload(body))))
    assert suite.tests[0].code == body
    assert screen_test_body(suite.tests[0].code) is not None
