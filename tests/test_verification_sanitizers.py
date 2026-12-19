from pathlib import Path
from unittest.mock import patch

from app.schemas_verification import GeneratedTest, TestSuite as VerificationTestSuite
from app.verification.sanitizers import run_sanitizers

FIXTURE = Path(__file__).resolve().parents[1] / "benchmarks/fixtures/calculator"
SOURCE = FIXTURE / "calculator.cpp"


def _suite():
    return VerificationTestSuite(target_function="add", tests=[GeneratedTest(
        name="adds", category="functional", intent="addition", code="EXPECT_EQ(add(1, 2), 3);")])


def test_clean_sanitizer_run_is_reported_as_positive():
    def execute(*args, **kwargs):
        kwargs["_after_run"](Path("/tmp"), False, "", "", 0)
        return []
    with patch("app.verification.sanitizers.shutil.which", return_value="g++"), patch(
        "app.verification.sanitizers.compile_and_run", side_effect=execute
    ) as run:
        report = run_sanitizers(_suite(), [SOURCE], [FIXTURE], "calculator.h")
    assert report.status == "clean"
    assert report.findings == []
    assert "detect_leaks=1" in report.detail
    assert run.call_args.kwargs["_run_env"]["ASAN_OPTIONS"] == "detect_leaks=1"
    assert run.call_args.kwargs["extra_cxxflags"] == ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-O1"]


def test_asan_output_maps_to_truncated_structured_finding():
    def execute(*args, **kwargs):
        kwargs["_after_run"](Path("/tmp"), False, "", "ERROR: AddressSanitizer: heap-buffer-overflow\n #0 0x in f " + str(SOURCE) + ":27:4\n" + "x" * 5000, 1)
        return []
    with patch("app.verification.sanitizers.shutil.which", return_value="g++"), patch(
        "app.verification.sanitizers.compile_and_run", side_effect=execute
    ):
        report = run_sanitizers(_suite(), [SOURCE], [FIXTURE], "calculator.h")
    assert report.status == "findings"
    assert len(report.findings) == 1
    assert report.findings[0].kind == "sanitizer"
    assert report.findings[0].severity == "high"
    assert report.findings[0].line == 27
    assert len(report.findings[0].message) <= 2000


def test_unsupported_compiler_reports_error_not_exception():
    with patch("app.verification.sanitizers.shutil.which", return_value=None):
        report = run_sanitizers(_suite(), [SOURCE], [FIXTURE], "calculator.h")
    assert report.status == "unavailable"
    assert report.findings == []
