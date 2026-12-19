"""ASan/UBSan execution for trusted fixture suites through the common executor."""

from dataclasses import dataclass
from pathlib import Path
import re
import shutil

from app.schemas_verification import Finding, TestSuite
from app.verification.executor import _trusted_fixture_paths, compile_and_run


@dataclass
class SanitizerReport:
    status: str
    findings: list[Finding]
    detail: str


def _finding(output: str, sources: list[Path]) -> Finding | None:
    match = re.search(
        r"(?:ERROR: (AddressSanitizer|UndefinedBehaviorSanitizer)|runtime error:)(.*?)(?=\n\s*SUMMARY:|\Z)",
        output, re.S,
    )
    if not match:
        return None
    source_paths = {str(path.resolve()) for path in sources}
    location_matches = list(re.finditer(r"((?:/|\w)[^\s:]*\.(?:cpp|cc|c|h)):(\d+)(?::\d+)?", output[match.start():]))
    preferred = next((item for item in location_matches if str(Path(item.group(1)).resolve()) in source_paths), None)
    location = preferred or (location_matches[0] if location_matches else None)
    file_name = str(Path(location.group(1)).resolve()) if location else str(sources[0])
    line = int(location.group(2)) if location else None
    indicator = match.group(1) or "UndefinedBehaviorSanitizer"
    source = "asan" if "AddressSanitizer" in indicator else "ubsan"
    block = output[match.start():match.start() + 1600].strip()
    return Finding(kind="sanitizer", severity="high", file=file_name, line=line,
                   message=f"source={source}; {block}"[:1990])


def run_sanitizers(
    suite: TestSuite,
    source_files: list[Path],
    include_dirs: list[Path],
    header_include: str,
    *,
    compile_timeout_s: float = 20,
    run_timeout_s: float = 10,
) -> SanitizerReport:
    try:
        sources = _trusted_fixture_paths(source_files)
        includes = _trusted_fixture_paths(include_dirs)
        if not shutil.which("g++"):
            return SanitizerReport("unavailable", [], "g++ not installed")
        def execute(leak_detection: bool):
            runtime_output = {"stdout": "", "stderr": "", "returncode": None}

            def capture(work, partial, stdout, stderr, returncode):
                runtime_output.update(stdout=stdout, stderr=stderr, returncode=returncode)

            results = compile_and_run(
                suite, sources, includes, header_include,
                compile_timeout_s=compile_timeout_s,
                run_timeout_s=run_timeout_s,
                extra_cxxflags=["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-O1"],
                _run_env={"ASAN_OPTIONS": f"detect_leaks={1 if leak_detection else 0}"},
                _after_run=capture,
            )
            output = runtime_output["stderr"] + "\n" + runtime_output["stdout"] + "\n" + "\n".join(result.message for result in results)
            return results, output

        results, output = execute(leak_detection=True)
        leak_unsupported = bool(re.search(r"detect_leaks\s+is\s+not\s+supported", output, re.I))
        if leak_unsupported:
            results, output = execute(leak_detection=False)
        finding = _finding(output, sources)
        if finding:
            detail = "ASan/UBSan finding; " + ("ASAN_OPTIONS=detect_leaks=0" if leak_unsupported else "ASAN_OPTIONS=detect_leaks=1")
            if leak_unsupported:
                detail += "; platform reports leak detection unsupported"
            return SanitizerReport("findings", [finding], detail)
        compile_errors = [result for result in results if result.status == "compile_error"]
        if compile_errors:
            message = compile_errors[0].message
            if "unavailable" in message.lower() or "not found" in message.lower():
                return SanitizerReport("unavailable", [], message[:1500])
            return SanitizerReport("error", [], f"sanitizer build failed: {message[:1500]}")
        if any(result.status == "timeout" for result in results):
            return SanitizerReport("error", [], "sanitizer run timed out")
        if any(result.status == "crash" for result in results):
            return SanitizerReport("error", [], f"test process crashed without a parsed sanitizer finding: {output[-1200:]}")
        detail = "ASan/UBSan clean; ASAN_OPTIONS=detect_leaks=1"
        if leak_unsupported:
            detail += "; leak detection unsupported on this platform"
        return SanitizerReport("clean", [], detail)
    except (OSError, RuntimeError, ValueError) as exc:
        message = str(exc)
        if "not found" in message.lower():
            return SanitizerReport("unavailable", [], message[:1500])
        return SanitizerReport("error", [], message[:1500])
