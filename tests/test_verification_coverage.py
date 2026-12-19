from pathlib import Path
from unittest.mock import patch

from app.schemas_verification import GeneratedTest, TestSuite as VerificationTestSuite
from app.verification.coverage import measure_coverage

FIXTURE = Path(__file__).resolve().parents[1] / "benchmarks/fixtures/calculator"
SOURCE = FIXTURE / "calculator.cpp"


def _suite():
    return VerificationTestSuite(target_function="add", tests=[GeneratedTest(
        name="adds", category="functional", intent="addition", code="EXPECT_EQ(add(1, 2), 3);")])


def test_missing_gcov_reports_unavailable_without_fake_zero_coverage():
    with patch("app.verification.coverage.shutil.which", return_value=None):
        report = measure_coverage(_suite(), [SOURCE], [FIXTURE], "calculator.h", SOURCE)
    assert report.status == "unavailable"
    assert report.line_coverage_pct is None
    assert report.branch_coverage_pct is None
    assert report.uncovered_lines == []


def test_parses_target_gcov_lines_branches_and_partial_execution():
    def execute(*args, **kwargs):
        hook = kwargs["_after_run"]
        work = Path("/tmp")
        with __import__("tempfile").TemporaryDirectory() as temp:
            work = Path(temp)
            (work / "calculator.cpp.gcov").write_text(
                "        -:    1:#include <x>\n       1:    2:int add(int a,int b) {\n       0:    3: if (a) return b;\nbranch 0 taken 100%\nbranch 1 never executed\n       1:    4:return 0;\n",
                encoding="utf-8")
            hook(work, True, "", "timeout", None)
        return []

    with patch("app.verification.coverage.shutil.which", side_effect=lambda name: "gcov" if name == "gcov" else None), patch(
        "app.verification.coverage.subprocess.run", return_value=__import__("types").SimpleNamespace(
            returncode=0, stdout="gcov test 1.0", stderr="")
    ), patch("app.verification.coverage.compile_and_run", side_effect=execute):
        report = measure_coverage(_suite(), [SOURCE], [FIXTURE], "calculator.h", SOURCE)
    assert report.status == "ok"
    assert report.line_coverage_pct == 66.66666666666667
    assert report.branch_coverage_pct == 50.0
    assert report.uncovered_lines == [3]
    assert "partial due to test crash/timeout" in report.detail


def test_rejects_target_outside_trusted_fixtures():
    report = measure_coverage(_suite(), [SOURCE], [FIXTURE], "calculator.h", Path(__file__).resolve())
    assert report.status == "error"
    assert report.line_coverage_pct is None
