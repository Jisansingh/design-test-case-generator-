from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.verification.static_analysis import run_static_analysis

FIXTURE = Path(__file__).resolve().parents[1] / "benchmarks/fixtures/calculator"
SOURCE, HEADER = FIXTURE / "calculator.cpp", FIXTURE / "calculator.h"


def test_missing_cppcheck_returns_install_hint_finding():
    with patch("app.verification.static_analysis.shutil.which", return_value=None):
        report = run_static_analysis(SOURCE, HEADER)
    assert report.status == "unavailable"
    assert len(report.findings) == 1
    assert report.findings[0].kind == "static"
    assert "brew install cppcheck" in report.findings[0].message


def test_cppcheck_xml_diagnostics_map_severity_location_and_source():
    xml = '''<?xml version="1.0"?><results><errors>
      <error id="x" severity="error" msg="bad" verbose="bad"><location file="calculator.cpp" line="12"/></error>
      <error id="y" severity="warning" msg="warn"><location file="calculator.h" line="4"/></error>
      <error id="z" severity="performance" msg="slow"><location file="calculator.cpp" line="20"/></error>
    </errors></results>'''
    results = [SimpleNamespace(stdout="cppcheck 2.0", stderr="", returncode=0),
               SimpleNamespace(stdout="", stderr=xml, returncode=0)]
    with patch("app.verification.static_analysis.shutil.which", return_value="cppcheck"), patch(
        "app.verification.static_analysis.subprocess.run", side_effect=results
    ) as run:
        report = run_static_analysis(SOURCE, HEADER)
    assert report.status == "ok"
    assert [finding.severity for finding in report.findings] == ["high", "medium", "low"]
    assert [finding.line for finding in report.findings] == [12, 4, 20]
    assert all(finding.kind == "static" and "source=cppcheck" in finding.message for finding in report.findings)
    command = run.call_args_list[1].args[0]
    assert "--xml" in command and "--enable=warning,performance,portability" in command
    assert command[-2:] == [str(SOURCE.resolve()), str(HEADER.resolve())]
    assert run.call_args_list[1].kwargs["shell"] is False


def test_cppcheck_timeout_is_reported():
    from subprocess import TimeoutExpired
    with patch("app.verification.static_analysis.shutil.which", return_value="cppcheck"), patch(
        "app.verification.static_analysis.subprocess.run", side_effect=[SimpleNamespace(stdout="v2", stderr=""), TimeoutExpired("cppcheck", 1)]
    ):
        report = run_static_analysis(SOURCE, HEADER, timeout_s=1)
    assert report.status == "error"
    assert "timed out" in report.detail
