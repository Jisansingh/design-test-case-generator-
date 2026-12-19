"""cppcheck integration for checked-in verification fixtures."""

from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import xml.etree.ElementTree as ET

from app.schemas_verification import Finding
from app.verification.executor import _FIXTURE_ROOT


@dataclass
class StaticAnalysisReport:
    status: str
    findings: list[Finding]
    detail: str


def run_static_analysis(target_file: Path, header_file: Path, *, timeout_s: float = 20) -> StaticAnalysisReport:
    """Run cppcheck on one trusted fixture source and its header, without a shell."""
    root = _FIXTURE_ROOT.resolve()
    try:
        target = Path(target_file).resolve(strict=True)
        header = Path(header_file).resolve(strict=True)
        if not target.is_relative_to(root) or not header.is_relative_to(root):
            raise ValueError("static analysis accepts trusted benchmark fixture files only")
        if target.suffix not in {".c", ".cc", ".cpp", ".cxx"} or header.suffix not in {".h", ".hpp"}:
            raise ValueError("static analysis requires one fixture source file and its header")
        tool = shutil.which("cppcheck")
        if not tool:
            finding = Finding(
                kind="static", severity="low", file=str(target), line=None,
                message="source=cppcheck; status unavailable: not installed. Install on macOS with `brew install cppcheck`.",
            )
            return StaticAnalysisReport("unavailable", [finding], "cppcheck not installed")
        version_result = subprocess.run([tool, "--version"], shell=False, capture_output=True,
                                        text=True, timeout=min(timeout_s, 5))
        version = (version_result.stdout or version_result.stderr).strip().splitlines()
        command = [tool, "--enable=warning,performance,portability", "--xml", "--xml-version=2",
                   str(target), str(header)]
        result = subprocess.run(command, shell=False, capture_output=True, text=True,
                                timeout=timeout_s, cwd=root)
        xml_output = result.stderr or result.stdout
        if not xml_output.strip():
            if result.returncode not in (0, 1):
                return StaticAnalysisReport("error", [], f"cppcheck exited {result.returncode}: {result.stderr[-1500:]}")
            return StaticAnalysisReport("ok", [], (version[0] if version else "cppcheck version unknown") + "; no diagnostics")
        try:
            root_node = ET.fromstring(xml_output)
        except ET.ParseError as exc:
            return StaticAnalysisReport("error", [], f"cppcheck returned invalid XML: {exc}; {xml_output[-1000:]}")
        findings = []
        for error in root_node.findall("./errors/error"):
            severity_name = (error.get("severity") or "warning").lower()
            severity = "high" if severity_name == "error" else "medium" if severity_name == "warning" else "low"
            location = error.find("location")
            file_name = location.get("file") if location is not None else str(target)
            line_value = location.get("line") if location is not None else None
            message = (error.get("msg") or "cppcheck diagnostic").strip()
            diagnostic_id = error.get("id")
            message = f"source=cppcheck id={diagnostic_id}; {message}" if diagnostic_id else f"source=cppcheck; {message}"
            findings.append(Finding(kind="static", severity=severity, file=file_name,
                                    line=int(line_value) if line_value and line_value.isdigit() else None,
                                    message=message[:1900]))
        tool_version = version[0] if version else "cppcheck version unknown"
        return StaticAnalysisReport("ok", findings, f"{tool_version}; target source and header only")
    except FileNotFoundError as exc:
        return StaticAnalysisReport("unavailable", [], f"tool unavailable: {exc.filename}")
    except subprocess.TimeoutExpired:
        return StaticAnalysisReport("error", [], "cppcheck timed out")
    except (OSError, ValueError) as exc:
        return StaticAnalysisReport("error", [], str(exc)[:1900])
