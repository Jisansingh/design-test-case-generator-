import pytest
from pydantic import ValidationError

from app.schemas_verification import (
    Finding,
    GeneratedTest,
    RunMetrics,
    TestResult as VerificationTestResult,
    TestSuite as VerificationTestSuite,
    VerificationRun,
)


def test_verification_models_accept_valid_data():
    generated = GeneratedTest(
        name="adds positive values",
        category="functional",
        intent="Verify addition",
        code="assert(add(2, 3) == 5);",
    )
    suite = VerificationTestSuite(target_function="add", tests=[generated])
    result = VerificationTestResult(name=generated.name, status="pass")
    finding = Finding(
        kind="coverage",
        severity="low",
        file="calculator.cpp",
        line=12,
        message="Uncovered branch",
    )
    metrics = RunMetrics(tests_total=1, passed=1, failed=0, line_coverage=None, branch_coverage=None, mutation_score=None)
    run = VerificationRun(
        run_id="run-1",
        repository_id="repo-1",
        status="completed",
        stage="finished",
        metrics=metrics,
        findings=[finding],
    )

    assert suite.tests == [generated]
    assert result.status == "pass"
    assert run.metrics.tests_total == 1
    assert run.findings == [finding]


def test_test_suite_rejects_empty_tests():
    with pytest.raises(ValidationError):
        VerificationTestSuite(target_function="add", tests=[])


def test_models_reject_invalid_literals():
    with pytest.raises(ValidationError):
        GeneratedTest(name="bad", category="other", intent="x", code="")
    with pytest.raises(ValidationError):
        VerificationTestResult(name="bad", status="skipped")
    with pytest.raises(ValidationError):
        VerificationRun(
            run_id="run-1",
            repository_id="repo-1",
            status="queued-ish",
            stage="queued",
        )


def test_optional_fields_and_collections_have_expected_defaults():
    result = VerificationTestResult(name="not run", status="timeout")
    run = VerificationRun(
        run_id="run-2",
        repository_id="repo-2",
        status="queued",
        stage="queued",
    )

    assert result.message == ""
    assert result.duration_ms is None
    assert run.metrics is None
    assert run.findings == []
