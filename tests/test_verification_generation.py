import json

import pytest

from app.verification.generation import (
    GenerationError, generate_suite, screen_test_body, test_rejection_reason as rejection_reason,
    vacuous_test_reason,
)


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


@pytest.mark.parametrize("label,canonical", [
    ("edge_case", "edge_case"), ("edge-case", "edge_case"), ("edge case", "edge_case"),
    ("FUNCTIONAL TESTING", "functional"), ("functional-test", "functional"),
    ("invalid input", "invalid"), ("invalid-test", "invalid"),
])
def test_category_spelling_variants_normalize(label, canonical):
    payload = valid_payload()
    payload["tests"][0]["category"] = label
    suite = generate(fake_complete(json.dumps(payload)))
    assert suite.tests[0].category == canonical


def test_validation_retry_includes_specific_error_and_succeeds_on_second_attempt():
    invalid = valid_payload()
    invalid["tests"][-1]["category"] = "edge case"
    seen = []

    def complete(system, user):
        seen.append(user)
        return json.dumps(invalid if len(seen) == 1 else valid_payload())

    suite = generate(complete)
    assert suite.target_function == "add"
    assert len(seen) == 2
    assert "suite must cover functional, edge_case, and invalid" in seen[1]


def test_generation_reports_validation_error_from_each_of_three_attempts():
    seen = []

    def complete(system, user):
        seen.append(user)
        return "not json" if len(seen) == 1 else json.dumps({"target_function": "wrong", "tests": []})

    with pytest.raises(GenerationError) as raised:
        generate(complete)
    assert len(seen) == 3
    assert "attempt 1: no JSON object found" in str(raised.value)
    assert "attempt 2:" in str(raised.value)
    assert "attempt 3:" in str(raised.value)
    assert "Attempt 1: no JSON object found" in seen[1]
    assert "Attempt 1: no JSON object found" in seen[2]
    assert "Attempt 2:" in seen[2]


def test_raises_generation_error_after_three_attempts():
    with pytest.raises(GenerationError):
        generate(fake_complete("bad", "still bad", "still invalid"))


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


@pytest.mark.parametrize("body", ["// only a comment", "/* EXPECT_EQ(x,y); */", "std::string note = \"EXPECT_TRUE(true);\";"])
def test_vacuous_bodies_with_no_live_assertion_are_rejected(body):
    assert vacuous_test_reason(body) is not None
    assert rejection_reason(body) is not None


def test_generation_prompt_requires_assertions_adversarial_inputs_and_defined_behavior():
    captured = {}

    def complete(system, user):
        captured["system"] = system
        return json.dumps(valid_payload())

    generate(complete)
    prompt = " ".join(captured["system"].lower().split())
    assert "assertion per test" in prompt
    assert "adversarial inputs" in prompt
    assert "in-range large values" in prompt
    assert "defined input" in prompt
    assert "never expect or test undefined behavior" in prompt
    assert "mathematically defined in c++17" in prompt
    assert "undefined behavior" in prompt
    assert "singleton, and large values" not in prompt
    assert "seeded_bugs" not in prompt


def test_expect_false_macro_is_present_in_rendered_harness():
    from app.schemas_verification import GeneratedTest, TestSuite
    from app.verification.harness import render_test_main

    suite = TestSuite(target_function="add", tests=[GeneratedTest(
        name="false condition", category="functional", intent="false is false",
        code="EXPECT_FALSE(false);")])
    assert "#define EXPECT_FALSE(cond)" in render_test_main(suite, "calculator.h")
