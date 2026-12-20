from pathlib import Path
from unittest.mock import patch

import pytest

from app.schemas_verification import GeneratedTest, TestSuite as VerificationTestSuite
from app.verification.coverage import measure_coverage, _parse_gcov_report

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


def test_parse_gcov_counts_style_branches(tmp_path):
    report = tmp_path / "calculator.cpp.gcov"
    report.write_text(
        "        -:    1:#include <x>\n"
        "        1:    2:int add(int a, int b) {\n"
        "        1:    3:    if (a > b)\n"
        "branch  0 taken 1\n"
        "branch  1 taken 0\n"
        "branch  2 never executed\n"
        "call    0 returned 100%\n"
        "        1:    4:        return a;\n"
        "        1:    5:    return b;\n",
        encoding="utf-8",
    )
    line_pct, branch_pct, uncovered = _parse_gcov_report(report)
    assert line_pct == 100.0
    assert uncovered == []
    assert branch_pct is not None
    assert branch_pct == pytest.approx(100 / 3)


def test_parse_gcov_all_branches_uncovered_is_real_zero(tmp_path):
    report = tmp_path / "calculator.cpp.gcov"
    report.write_text(
        "        1:    1:int add(int a, int b) {\n"
        "        1:    2:    if (a > b)\n"
        "branch  0 taken 0\n"
        "branch  1 taken 0%\n"
        "branch  2 never executed\n"
        "        1:    3:        return a;\n",
        encoding="utf-8",
    )
    _, branch_pct, _ = _parse_gcov_report(report)
    assert branch_pct is not None
    assert branch_pct == 0.0


def test_parse_gcov_without_branch_lines_reports_none(tmp_path):
    report = tmp_path / "calculator.cpp.gcov"
    report.write_text(
        "        1:    1:int add(int a, int b) {\n"
        "        1:    2:    return a + b;\n"
        "        1:    3:}\n",
        encoding="utf-8",
    )
    _, branch_pct, _ = _parse_gcov_report(report)
    assert branch_pct is None
