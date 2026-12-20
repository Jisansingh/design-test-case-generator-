"""Target-file line and branch coverage for trusted benchmark fixtures."""

from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import subprocess

from app.schemas_verification import TestSuite
from app.verification.executor import _FIXTURE_ROOT, _trusted_fixture_paths, compile_and_run


@dataclass
class CoverageReport:
    target_file: str
    line_coverage_pct: float | None
    branch_coverage_pct: float | None
    uncovered_lines: list[int]
    status: str
    detail: str


def _parse_gcov_report(path: Path) -> tuple[float | None, float | None, list[int]]:
    executable, branches = [], []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.match(r"\s*([^:]+):\s*(\d+):(.*)", line)
        if match:
            count, number, code = match.groups()
            if code.strip() and count.strip() != "-":
                count = count.strip()
                executable.append((int(number), count.isdigit() and int(count) > 0))
            continue
        branch = re.match(r"\s*branch\s+\d+\s+taken\s+(\d+)%?(?:\s|$)", line)
        if branch:
            branches.append(int(branch.group(1)) > 0)
        elif re.match(r"\s*branch\s+\d+\s+never executed\b", line):
            branches.append(False)
    line_pct = 100 * sum(hit for _, hit in executable) / len(executable) if executable else None
    branch_pct = 100 * sum(branches) / len(branches) if branches else None
    uncovered = [number for number, hit in executable if not hit][:200]
    return line_pct, branch_pct, uncovered


def _coverage_report_in_dir(work: Path, target: Path, timeout_s: float) -> tuple[Path | None, str]:
    gcov = shutil.which("gcov")
    llvm_cov = shutil.which("llvm-cov")
    commands = []
    if gcov:
        commands.append(("gcov", [gcov, "-b", "-c", "-o", str(work), str(target)]))
    if llvm_cov:
        commands.append(("llvm-cov gcov", [llvm_cov, "gcov", "-b", "-c", "-o", str(work), str(target)]))
    if not commands:
        return None, "gcov and llvm-cov gcov are not installed"

    notes = sorted(work.glob(f"*-{target.stem}.gcno"))
    if notes:
        for _name, command in commands:
            command[command.index("-o") + 1] = str(notes[0])

    errors = []
    for name, command in commands:
        try:
            result = subprocess.run(command, shell=False, cwd=work, capture_output=True,
                                    text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired:
            errors.append(f"{name} timed out")
            continue
        reports = sorted(work.glob("*.gcov"))
        target_reports = [item for item in reports if item.name == f"{target.name}.gcov"]
        if result.returncode == 0 and target_reports:
            version_command = [gcov, "--version"] if name == "gcov" else [llvm_cov, "--version"]
            try:
                version = subprocess.run(version_command, shell=False, cwd=work,
                                         capture_output=True, text=True, timeout=5)
                version_line = (version.stdout or version.stderr).splitlines()[0]
            except (subprocess.TimeoutExpired, IndexError):
                version_line = f"{name} version unavailable"
            return target_reports[0], f"{version_line}; via {name}; target source only"
        errors.append(f"{name} could not read coverage data: {(result.stderr or result.stdout)[-700:]}")
    return None, "; ".join(errors)[-1500:]


def measure_coverage(
    suite: TestSuite,
    source_files: list[Path],
    include_dirs: list[Path],
    header_include: str,
    target_file: Path,
    *,
    compile_timeout_s: float = 20,
    run_timeout_s: float = 10,
) -> CoverageReport:
    target_label = Path(target_file).name
    try:
        sources = _trusted_fixture_paths(source_files)
        includes = _trusted_fixture_paths(include_dirs)
        target = Path(target_file).resolve(strict=True)
        if not target.is_relative_to(_FIXTURE_ROOT.resolve()) or target not in sources:
            raise ValueError("target_file must be one of the trusted fixture source files")
    except (OSError, RuntimeError, ValueError) as exc:
        return CoverageReport(target_label, None, None, [], "error", str(exc)[:1500])

    if not shutil.which("gcov") and not shutil.which("llvm-cov"):
        return CoverageReport(target_label, None, None, [], "unavailable",
                              "gcov and llvm-cov gcov are not installed")

    details = {}

    def capture(work: Path, partial: bool, stdout: str, stderr: str, returncode: int | None) -> None:
        report_path, detail = _coverage_report_in_dir(work, target, timeout_s=15)
        if report_path is None:
            details.update(status="unavailable", detail=detail)
            return
        line_pct, branch_pct, uncovered = _parse_gcov_report(report_path)
        details.update(status="ok", line=line_pct, branch=branch_pct, uncovered=uncovered,
                       detail=detail + ("; partial due to test crash/timeout" if partial else ""))

    results = compile_and_run(
        suite, sources, includes, header_include,
        compile_timeout_s=compile_timeout_s, run_timeout_s=run_timeout_s,
        extra_cxxflags=["--coverage"], _after_run=capture,
    )
    if not details:
        if any(item.status == "compile_error" for item in results):
            message = next((item.message for item in results if item.status == "compile_error"), "coverage compilation failed")
            return CoverageReport(target_label, None, None, [], "error", message[:1500])
        return CoverageReport(target_label, None, None, [], "error", "coverage artifacts were not captured")
    if details["status"] != "ok":
        return CoverageReport(target_label, None, None, [], details["status"], details["detail"])
    return CoverageReport(target_label, details["line"], details["branch"], details["uncovered"],
                          "ok", details["detail"])
