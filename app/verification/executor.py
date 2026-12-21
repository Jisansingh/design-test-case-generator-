"""Compile and run tests against trusted checked-in benchmark fixtures only.

This executes native code on the host. Do not pass uploaded or otherwise
untrusted repository sources here; they must wait for the Docker sandbox.
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from app.schemas_verification import TestResult, TestSuite
from app.verification.harness import render_test_main

_FIXTURE_ROOT = Path(__file__).resolve().parents[2] / "benchmarks" / "fixtures"
_MAX_ERROR_BYTES = 4096
_ALLOWED_EXTRA_CXXFLAGS = {
    "--coverage",
    "-fsanitize=address,undefined",
    "-fno-sanitize-recover=all",
    "-O1",
}


def _trusted_fixture_paths(
    paths: list[Path], *, extra_root: Path | None = None
) -> list[Path]:
    resolved = []
    root = _FIXTURE_ROOT.resolve()
    extra = extra_root.resolve() if extra_root is not None else None
    for path in paths:
        item = Path(path).resolve(strict=True)
        if not item.is_relative_to(root) and (extra is None or not item.is_relative_to(extra)):
            raise ValueError("Only checked-in benchmark fixture paths are allowed")
        resolved.append(item)
    return resolved


def _trusted_header(header_include: str, include_dirs: list[Path]) -> str:
    """Validate and return a relative header path found under an approved include dir."""
    if not isinstance(header_include, str) or not header_include:
        raise ValueError("header_include must be a non-empty relative fixture path")
    if any(char in header_include for char in ('"', "'", "\\", "\n", "\r", "\x00")):
        raise ValueError("header_include contains unsupported path characters")
    header = Path(header_include)
    if header.is_absolute() or any(part in {"..", ""} for part in header.parts):
        raise ValueError("header_include must not be absolute or traverse directories")
    for directory in include_dirs:
        candidate = (directory / header).resolve()
        if candidate.is_relative_to(directory) and candidate.is_file():
            return header.as_posix()
    raise ValueError("header_include must resolve to a file under a trusted include directory")


def _tail(text: str, limit: int = _MAX_ERROR_BYTES) -> str:
    return text[-limit:]


def compile_and_run(
    suite: TestSuite,
    source_files: list[Path],
    include_dirs: list[Path],
    header_include: str,
    *,
    compile_timeout_s: float = 20,
    run_timeout_s: float = 10,
    extra_cxxflags: list[str] | None = None,
    _run_env: dict[str, str] | None = None,
    _after_run: Callable[[Path, bool, str, str, int | None], None] | None = None,
    _trusted_temp_root: Path | None = None,
) -> list[TestResult]:
    """Run a suite against trusted fixtures only; never use with untrusted repo code."""
    sources = _trusted_fixture_paths(source_files, extra_root=_trusted_temp_root)
    includes = _trusted_fixture_paths(include_dirs, extra_root=_trusted_temp_root)
    flags = extra_cxxflags or []
    if any(flag not in _ALLOWED_EXTRA_CXXFLAGS for flag in flags):
        return [TestResult(name=test.name, status="compile_error", message="unsupported extra compiler flag") for test in suite.tests]
    if _run_env and set(_run_env) - {"ASAN_OPTIONS"}:
        return [TestResult(name=test.name, status="compile_error", message="unsupported isolated runtime environment option") for test in suite.tests]
    try:
        safe_header = _trusted_header(header_include, includes)
    except (OSError, RuntimeError, ValueError) as exc:
        return [TestResult(name=test.name, status="compile_error", message=_tail(str(exc))) for test in suite.tests]
    results = []
    with tempfile.TemporaryDirectory(prefix="ai-test-verification-") as temp:
        work = Path(temp)
        main = work / "test_main.cpp"
        binary = work / "verification_tests"
        main.write_text(render_test_main(suite, safe_header), encoding="utf-8")
        command = ["g++", "-std=c++17", "-Wall", "-Wextra", "-g", "-O0"]
        command.extend(flags)
        command.extend(f"-I{path}" for path in includes)
        command.extend(str(path) for path in sources)
        command.extend([str(main), "-o", str(binary)])
        try:
            compiled = subprocess.run(
                command, shell=False, timeout=compile_timeout_s,
                capture_output=True, text=True, cwd=work,
            )
        except subprocess.TimeoutExpired as exc:
            error = exc.stderr or "compiler timed out"
            if isinstance(error, bytes):
                error = error.decode("utf-8", errors="replace")
            message = _tail(str(error)) or "compiler timed out"
            return [TestResult(name=test.name, status="compile_error", message=message) for test in suite.tests]
        except (OSError, ValueError) as exc:
            return [TestResult(name=test.name, status="compile_error", message=_tail(str(exc))) for test in suite.tests]
        if compiled.returncode != 0:
            return [TestResult(name=test.name, status="compile_error", message=_tail(compiled.stderr)) for test in suite.tests]

        try:
            # Do not inherit the host environment (API keys, tokens, proxy
            # variables, etc.) into the compiled test process. Only PATH is
            # passed through; the temp workdir is HOME/TMPDIR, locale is fixed,
            # and validated options such as ASAN_OPTIONS may be added.
            runtime_env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(work),
                "TMPDIR": str(work),
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
            }
            runtime_env.update(_run_env or {})
            process = subprocess.run(
                [str(binary)], shell=False, timeout=run_timeout_s,
                capture_output=True, text=True, cwd=work, env=runtime_env,
            )
            timed_out = False
            stdout, stderr, returncode = process.stdout, process.stderr, process.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes): stdout = stdout.decode("utf-8", errors="replace")
            if isinstance(stderr, bytes): stderr = stderr.decode("utf-8", errors="replace")
            returncode = None
        if _after_run:
            try:
                _after_run(work, timed_out or returncode != 0, stdout, stderr, returncode)
            except Exception:
                # Optional internal report hooks must not change ordinary test results.
                pass
        parsed = []
        for line in stdout.splitlines():
            try:
                item = json.loads(line)
                parsed.append(item if isinstance(item, dict) else {})
            except (json.JSONDecodeError, TypeError):
                parsed.append({})
        for index, test in enumerate(suite.tests):
            item = parsed[index] if index < len(parsed) else {}
            if item.get("name") == test.name and item.get("status") in {"pass", "fail", "crash"}:
                results.append(TestResult(name=test.name, status=item["status"], message=str(item.get("message", ""))))
            elif timed_out:
                results.append(TestResult(name=test.name, status="timeout", message=_tail(str(stderr)) or "test process timed out"))
            else:
                msg = f"process exited with code {returncode}; {_tail(str(stderr))}".strip()
                results.append(TestResult(name=test.name, status="crash", message=msg))
    return results
