"""Verification job runner: pipeline orchestration, scrubbing, report building.

Execution is limited to trusted checked-in fixtures resolved by
:mod:`app.verification.fixtures`; uploaded repositories and arbitrary paths are
never compiled or run here. Generated C++ test bodies are screened and then
executed through the existing verification engine primitives only.

One module-level single-worker ThreadPoolExecutor serializes submitted jobs
(one job executes at a time). Routes call :func:`submit_job` so tests can
monkeypatch the module attribute. The default completion factory reads
``GROQ_API_KEY`` at call time; no key is ever logged or persisted.
"""

from __future__ import annotations

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from app.config import get_groq_model
from app.schemas_verification import GeneratedTest, TestResult, TestSuite
from app.verification.coverage import measure_coverage
from app.verification.executor import compile_and_run
from app.verification.fixtures import FIXTURE_ROOT, resolve_function
from app.verification.generation import (
    GenerationError,
    generate_suite,
    repair_test,
    test_rejection_reason,
)
from app.verification.job_store import JobStore, get_store, is_valid_job_id
from app.verification.sanitizers import run_sanitizers
from app.verification.static_analysis import run_static_analysis

CompleteFn = Callable[[str, str], str]

MAX_ERROR_CHARS = 400
MAX_FIELD_CHARS = 1500
# Single source of truth for the production verification completion call
# (also read by scripts/run_benchmark.py so report metadata cannot drift).
COMPLETION_TEMPERATURE = 0.2
COMPLETION_REASONING_EFFORT = "low"
COMPLETION_MAX_TOKENS = 2048
_FIXTURE_ROOT_TEXT = str(FIXTURE_ROOT).replace("\\", "/").rstrip("/")

_ABSOLUTE_PATH_PATTERN = re.compile(
    r"(?<![\w.-])"
    r"(?:/(?:Users|home|private|var|tmp|opt|etc|root|mnt|srv|usr|bin|"
    r"Applications|Library|System|Volumes)(?:/[^\s\"'`<>|,;)\]}]*)?"
    r"|[A-Za-z]:[\\/][^\s\"'`<>|,;)\]}]*)"
)
_GROQ_TOKEN_PATTERN = re.compile(r"gsk_[A-Za-z0-9_-]+")
_SECRET_ENV_NAMES = ("GROQ_API_KEY", "VERIFICATION_DB_PATH")


class JobError(RuntimeError):
    """Raised when a verification job cannot proceed (configuration etc.)."""


def _utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def scrub_text(
    value: object,
    *,
    limit: int | None = MAX_FIELD_CHARS,
    first_line: bool = False,
    collapse_whitespace: bool = False,
) -> str:
    """Scrub untrusted or host-derived text before persisting or returning it.

    - ``first_line=True`` drops tracebacks/stack output after the first line.
    - Environment secret values (``GROQ_API_KEY``, ``VERIFICATION_DB_PATH``)
      and ``gsk_...`` tokens are redacted.
    - Absolute paths under the trusted fixture root become relative; other
      POSIX/Windows absolute paths (including ``/private/var/folders``) become
      ``<path>``.
    - ``limit`` caps the returned length (``None`` disables truncation).
    """
    text = "" if value is None else str(value)
    if first_line:
        stripped = text.strip()
        lines = stripped.splitlines()
        text = lines[0] if lines else ""
    for name in _SECRET_ENV_NAMES:
        secret = os.getenv(name)
        if secret:
            text = text.replace(secret, "[redacted]")
    if _FIXTURE_ROOT_TEXT:
        text = text.replace(_FIXTURE_ROOT_TEXT + "/", "")
        text = text.replace(_FIXTURE_ROOT_TEXT, ".")
    text = _ABSOLUTE_PATH_PATTERN.sub("<path>", text)
    text = _GROQ_TOKEN_PATTERN.sub("[redacted]", text)
    if collapse_whitespace:
        text = re.sub(r"\s+", " ", text).strip()
    if limit is not None:
        text = text[:limit]
    return text


def sanitize_error(value: object) -> str:
    """Return a path-free, secret-free, single-line error string (max 400 chars)."""
    return scrub_text(
        value, limit=MAX_ERROR_CHARS, first_line=True, collapse_whitespace=True
    )


def get_complete_fn() -> CompleteFn:
    """Build the Groq completion callable, reading ``GROQ_API_KEY`` at call time."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise JobError(
            "LLM API key is not configured. Set GROQ_API_KEY locally and retry."
        )
    try:
        from groq import Groq
    except ImportError as exc:
        raise JobError("Groq client dependency is not installed.") from exc
    client = Groq(api_key=api_key, timeout=60.0)

    def complete(system: str, user: str) -> str:
        response = client.chat.completions.create(
            model=get_groq_model(),
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=COMPLETION_TEMPERATURE,
            reasoning_effort=COMPLETION_REASONING_EFFORT,
            max_completion_tokens=COMPLETION_MAX_TOKENS,
        )
        return response.choices[0].message.content or ""

    return complete


@contextmanager
def _stage(store: JobStore, job_id: str, name: str) -> Iterator[dict]:
    """Persist stage start/finish, marking the stage failed on exceptions."""
    store.start_stage(job_id, name)
    state = {"status": "failed", "detail": ""}
    try:
        yield state
    except Exception as exc:
        try:
            store.finish_stage(job_id, name, "failed", sanitize_error(exc))
        except Exception:
            pass
        raise
    else:
        store.finish_stage(
            job_id, name, state["status"], scrub_text(state["detail"], limit=MAX_FIELD_CHARS)
        )


def _skipped_coverage(detail: str) -> dict:
    return {
        "status": "skipped",
        "line_coverage_pct": None,
        "branch_coverage_pct": None,
        "uncovered_lines": [],
        "detail": detail,
    }


def _skipped_tool(detail: str) -> dict:
    return {"status": "skipped", "findings": [], "detail": detail}


def _single(suite: TestSuite, context: dict) -> TestResult:
    return compile_and_run(
        suite,
        [context["source_path"]],
        [context["fixture_dir"]],
        context["header_path"].name,
    )[0]


def execute_job(
    job_id: str,
    *,
    complete: CompleteFn | None = None,
    store: JobStore | None = None,
) -> None:
    """Run the full verification pipeline for one queued job.

    Synchronous and idempotent: a job is atomically claimed from ``queued`` to
    ``running``; if the claim fails (unknown, already started, or finished) the
    call returns without doing work. Any exception marks the job failed with a
    sanitized error so it never remains ``running``. ``GenerationError`` raw
    model output is never persisted.
    """
    store = store if store is not None else get_store()
    if not is_valid_job_id(job_id):
        return
    job = store.get_job(job_id)
    if job is None or job.get("status") != "queued":
        return
    claimed = store.claim_job(job_id)
    if claimed is None:
        return

    fixture = claimed["fixture"]
    function = claimed["function"]
    created_at = claimed["created_at"]
    started_at = claimed["started_at"]
    options = {
        key: bool((claimed.get("options") or {}).get(key, True))
        for key in ("coverage", "sanitizers", "static")
    }
    model = get_groq_model()

    try:
        with _stage(store, job_id, "generate") as stage:
            context = resolve_function(fixture, function)
            run_complete = complete if complete is not None else get_complete_fn()
            suite = generate_suite(
                run_complete,
                function_name=context["function"],
                signature=context["signature"],
                function_source=context["function_source"],
                header_context=context["header"],
            )
            stage["status"] = "ok"
            stage["detail"] = f"generated {len(suite.tests)} tests"

        with _stage(store, job_id, "screen") as stage:
            rejected: dict[str, str] = {}
            vacuous = safety = 0
            candidates: list[GeneratedTest] = []
            for test in suite.tests:
                reason = test_rejection_reason(test.code)
                if reason:
                    rejected[test.name] = reason
                    if reason.startswith("rejected as vacuous"):
                        vacuous += 1
                    else:
                        safety += 1
                else:
                    candidates.append(test)
            stage["status"] = "ok" if candidates else "failed"
            stage["detail"] = (
                f"accepted {len(candidates)}, rejected {len(rejected)} "
                f"(safety {safety}, vacuous {vacuous})"
            )
        if not candidates:
            for name in ("compile", "repair", "execute", "coverage", "sanitizers", "static"):
                store.start_stage(job_id, name)
                store.finish_stage(job_id, name, "skipped", "all generated tests rejected")
            store.update_job(
                job_id,
                status="failed",
                error="All generated tests were rejected by the safety screen",
                completed_at=_utc_now(),
            )
            return

        results: dict[str, TestResult] = {}
        compile_failures: list[GeneratedTest] = []
        compiled: list[GeneratedTest] = []
        with _stage(store, job_id, "compile") as stage:
            for test in candidates:
                one = TestSuite(target_function=context["function"], tests=[test])
                result = _single(one, context)
                results[test.name] = result
                if result.status != "compile_error":
                    compiled.append(test)
                else:
                    compile_failures.append(test)
            compile_success_before = len(compiled)
            stage["status"] = "ok"
            stage["detail"] = (
                f"{len(compiled)} of {len(candidates)} compiled on first attempt"
            )

        repair_rounds: dict[str, int] = {}
        repaired = unresolved = rejected_in_repair = 0
        with _stage(store, job_id, "repair") as stage:
            for original in compile_failures:
                current = original
                rounds = 0
                original_error = results[original.name].message
                last_error = original_error
                while True:
                    if rounds >= 3:
                        results[original.name] = TestResult(
                            name=original.name,
                            status="compile_error",
                            message="unrepaired after 3 rounds: " + original_error[:1000],
                        )
                        repair_rounds[original.name] = rounds
                        unresolved += 1
                        break
                    try:
                        fixed = repair_test(
                            run_complete,
                            test=current,
                            error=last_error,
                            signature=context["signature"],
                            header_context=context["header"],
                        )
                    except GenerationError:
                        rounds += 1
                        continue
                    reason = test_rejection_reason(fixed.code)
                    if reason:
                        rejected[original.name] = reason
                        if reason.startswith("rejected as vacuous"):
                            vacuous += 1
                        else:
                            safety += 1
                        rejected_in_repair += 1
                        repair_rounds[original.name] = rounds + 1
                        break
                    current = fixed
                    result = _single(
                        TestSuite(target_function=context["function"], tests=[current]),
                        context,
                    )
                    rounds += 1
                    if result.status != "compile_error":
                        results[original.name] = result
                        repair_rounds[original.name] = rounds
                        compiled.append(current)
                        repaired += 1
                        break
                    last_error = result.message
            stage["status"] = "ok"
            stage["detail"] = (
                f"repaired {repaired}, unresolved {unresolved}, "
                f"rejected in repair {rejected_in_repair}"
            )

        compile_success_after = sum(
            1
            for test in candidates
            if test.name not in rejected
            and results[test.name].status != "compile_error"
        )

        with _stage(store, job_id, "execute") as stage:
            executed = [
                result
                for name, result in results.items()
                if name not in rejected
                and result.status in {"pass", "fail", "crash", "timeout"}
            ]
            passed_now = sum(result.status == "pass" for result in executed)
            stage["status"] = "ok"
            stage["detail"] = (
                f"executed {len(executed)} tests: {passed_now} passed, "
                f"{len(executed) - passed_now} failed/crashed/timed out"
            )

        coverage_result = _skipped_coverage("disabled")
        with _stage(store, job_id, "coverage") as stage:
            if not options["coverage"]:
                stage["status"] = "skipped"
                stage["detail"] = "disabled"
            elif not compiled:
                coverage_result = _skipped_coverage("no compiled tests")
                stage["status"] = "skipped"
                stage["detail"] = "no compiled tests"
            else:
                report = measure_coverage(
                    TestSuite(target_function=context["function"], tests=compiled),
                    [context["source_path"]],
                    [context["fixture_dir"]],
                    context["header_path"].name,
                    context["source_path"],
                )
                coverage_result = {
                    "status": report.status,
                    "line_coverage_pct": report.line_coverage_pct,
                    "branch_coverage_pct": report.branch_coverage_pct,
                    "uncovered_lines": list(report.uncovered_lines),
                    "detail": report.detail,
                }
                stage["status"] = {
                    "ok": "ok",
                    "unavailable": "unavailable",
                    "error": "error",
                }.get(report.status, "error")
                stage["detail"] = report.detail

        sanitizer_result = _skipped_tool("disabled")
        with _stage(store, job_id, "sanitizers") as stage:
            if not options["sanitizers"]:
                stage["status"] = "skipped"
                stage["detail"] = "disabled"
            elif not compiled:
                sanitizer_result = _skipped_tool("no compiled tests")
                stage["status"] = "skipped"
                stage["detail"] = "no compiled tests"
            else:
                report = run_sanitizers(
                    TestSuite(target_function=context["function"], tests=compiled),
                    [context["source_path"]],
                    [context["fixture_dir"]],
                    context["header_path"].name,
                )
                mapped = {
                    "clean": "ok",
                    "findings": "failed",
                    "unavailable": "unavailable",
                    "error": "error",
                }.get(report.status, "error")
                sanitizer_result = {
                    "status": mapped,
                    "findings": [finding.model_dump() for finding in report.findings],
                    "detail": report.detail,
                }
                stage["status"] = mapped
                stage["detail"] = report.detail

        static_result = _skipped_tool("disabled")
        with _stage(store, job_id, "static") as stage:
            if not options["static"]:
                stage["status"] = "skipped"
                stage["detail"] = "disabled"
            else:
                report = run_static_analysis(context["source_path"], context["header_path"])
                mapped = {
                    "ok": "ok",
                    "unavailable": "unavailable",
                    "error": "error",
                }.get(report.status, "error")
                static_result = {
                    "status": mapped,
                    "findings": [finding.model_dump() for finding in report.findings],
                    "detail": report.detail,
                }
                stage["status"] = mapped
                stage["detail"] = report.detail

        completed_at = _utc_now()
        compiled_by_name = {test.name: test for test in compiled}
        final_tests = [compiled_by_name.get(test.name, test) for test in candidates]
        report = build_report(
            job_id=job_id,
            fixture=fixture,
            function=function,
            model=model,
            options=options,
            created_at=created_at,
            started_at=started_at,
            completed_at=completed_at,
            tests=final_tests,
            rejected=rejected,
            results=results,
            repair_rounds=repair_rounds,
            compile_success_before_repair=compile_success_before,
            compile_success_after_repair=compile_success_after,
            coverage=coverage_result,
            sanitizers=sanitizer_result,
            static=static_result,
        )
        store.update_job(
            job_id,
            status="succeeded",
            result=report,
            completed_at=completed_at,
            stage="completed",
        )
    except Exception as exc:
        try:
            store.update_job(
                job_id,
                status="failed",
                error=sanitize_error(exc),
                completed_at=_utc_now(),
            )
        except Exception:
            pass


def _clean_findings(findings: list[dict], default_kind: str) -> list[dict]:
    cleaned = []
    for finding in findings or []:
        item = dict(finding)
        kind = item.get("kind")
        severity = item.get("severity")
        line = item.get("line")
        cleaned.append(
            {
                "kind": kind if kind in {"sanitizer", "static", "coverage", "mutation", "compile"} else default_kind,
                "severity": severity if severity in {"low", "medium", "high", "critical"} else "low",
                "file": scrub_text(item.get("file", ""), limit=MAX_FIELD_CHARS),
                "line": line if isinstance(line, int) and not isinstance(line, bool) else None,
                "message": scrub_text(item.get("message", ""), limit=MAX_FIELD_CHARS),
            }
        )
    return cleaned


def build_report(
    *,
    job_id: str,
    fixture: str,
    function: str,
    model: str,
    options: dict,
    created_at: str,
    started_at: str | None,
    completed_at: str,
    tests: list[GeneratedTest],
    rejected: dict[str, str],
    results: dict[str, TestResult],
    repair_rounds: dict[str, int],
    compile_success_before_repair: int,
    compile_success_after_repair: int,
    coverage: dict,
    sanitizers: dict,
    static: dict,
) -> dict:
    """Build the persisted/returned report dict with the exact contract keys.

    Every string value is scrubbed through :func:`scrub_text` so no absolute
    host paths, secrets, or tracebacks reach persisted or API output.
    """
    test_rows: list[dict] = []
    passed = failed = executed = failed_only = crashed = compile_errors = 0
    for test in tests:
        if test.name in rejected:
            status = "rejected"
            message = ""
        else:
            result = results.get(test.name)
            if result is None:
                status = "compile_error"
                message = "no execution result recorded"
            else:
                status = result.status
                message = scrub_text(result.message, limit=MAX_FIELD_CHARS)
        if status == "pass":
            passed += 1
        elif status in {"fail", "crash", "timeout", "compile_error"}:
            failed += 1
        if status in {"pass", "fail", "crash", "timeout"}:
            executed += 1
        if status == "fail":
            failed_only += 1
        if status in {"crash", "timeout"}:
            crashed += 1
        if status == "compile_error":
            compile_errors += 1
        test_rows.append(
            {
                "name": scrub_text(test.name, limit=200),
                "category": test.category,
                "intent": scrub_text(test.intent, limit=500),
                "code": scrub_text(test.code, limit=MAX_FIELD_CHARS),
                "status": status,
                "message": message,
                "repair_rounds": int(repair_rounds.get(test.name, 0)),
            }
        )

    rejected_rows = [
        {
            "name": scrub_text(test.name, limit=200),
            "reason": scrub_text(rejected[test.name], limit=MAX_FIELD_CHARS),
        }
        for test in tests
        if test.name in rejected
    ]

    coverage_clean = {
        "status": coverage.get("status", "skipped"),
        "line_coverage_pct": coverage.get("line_coverage_pct"),
        "branch_coverage_pct": coverage.get("branch_coverage_pct"),
        "uncovered_lines": [
            int(item)
            for item in (coverage.get("uncovered_lines") or [])
            if isinstance(item, int) and not isinstance(item, bool)
        ][:200],
        "detail": scrub_text(coverage.get("detail", ""), limit=MAX_FIELD_CHARS),
    }
    sanitizer_findings = _clean_findings(sanitizers.get("findings"), "sanitizer")
    sanitizers_clean = {
        "status": sanitizers.get("status", "skipped"),
        "findings": sanitizer_findings,
        "detail": scrub_text(sanitizers.get("detail", ""), limit=MAX_FIELD_CHARS),
    }
    static_findings = _clean_findings(static.get("findings"), "static")
    static_clean = {
        "status": static.get("status", "skipped"),
        "findings": static_findings,
        "detail": scrub_text(static.get("detail", ""), limit=MAX_FIELD_CHARS),
    }
    findings = sanitizer_findings + static_findings
    sanitizer_count = sum(1 for finding in findings if finding["kind"] == "sanitizer")

    verdict = (
        "passed"
        if failed == 0 and passed > 0 and sanitizer_count == 0
        else "failed"
    )
    if verdict == "passed":
        verdict_summary = (
            f"PASSED: {passed}/{executed} executed tests passed; "
            f"{sanitizer_count} sanitizer finding{'s' if sanitizer_count != 1 else ''}."
        )
    else:
        parts = [
            f"{failed_only} failed",
            f"{crashed} crashed/timed out",
            f"{compile_errors} compile error{'s' if compile_errors != 1 else ''}",
        ]
        if rejected_rows:
            parts.append(f"{len(rejected_rows)} rejected")
        verdict_summary = (
            f"FAILED: {', '.join(parts)}; "
            f"{sanitizer_count} sanitizer finding{'s' if sanitizer_count != 1 else ''}."
        )

    return {
        "job_id": job_id,
        "fixture": fixture,
        "function": function,
        "model": scrub_text(model, limit=200),
        "options": {
            "coverage": bool(options.get("coverage", True)),
            "sanitizers": bool(options.get("sanitizers", True)),
            "static": bool(options.get("static", True)),
        },
        "created_at": created_at,
        "started_at": started_at,
        "completed_at": completed_at,
        "verdict": verdict,
        "verdict_summary": scrub_text(verdict_summary, limit=MAX_FIELD_CHARS),
        "summary": {
            "tests_generated": len(tests),
            "tests_rejected": len(rejected_rows),
            "tests_executed": executed,
            "passed": passed,
            "failed": failed,
            "compile_success_before_repair": int(compile_success_before_repair),
            "compile_success_after_repair": int(compile_success_after_repair),
        },
        "tests": test_rows,
        "rejected": rejected_rows,
        "coverage": coverage_clean,
        "sanitizers": sanitizers_clean,
        "static": static_clean,
        "findings": findings,
    }


def _md_cell(value: object) -> str:
    text = "" if value is None else str(value)
    text = text.replace("|", "\\|")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _pct(value: object) -> str:
    if value is None:
        return "unavailable"
    return f"{float(value):.1f}%"


def _finding_lines(findings: list[dict]) -> list[str]:
    if not findings:
        return ["none"]
    lines = []
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        location = finding.get("file", "")
        if finding.get("line") is not None:
            location = f"{location}:{finding['line']}"
        lines.append(
            f"- [{finding.get('severity', 'low')}] {location} — {finding.get('message', '')}"
        )
    return lines or ["none"]


def render_markdown(report: dict) -> str:
    """Render a verification report dict as a self-contained Markdown document."""
    options = report.get("options") or {}
    summary = report.get("summary") or {}
    lines: list[str] = ["# Verification Report", ""]
    lines.append(f"- **Job ID:** {report.get('job_id', '')}")
    lines.append(
        f"- **Target:** {report.get('fixture', '')}::{report.get('function', '')}"
    )
    lines.append(f"- **Model:** {report.get('model', '')}")
    lines.append(
        "- **Options:** "
        f"coverage={bool(options.get('coverage'))}, "
        f"sanitizers={bool(options.get('sanitizers'))}, "
        f"static={bool(options.get('static'))}"
    )
    lines.append(f"- **Created:** {report.get('created_at', '')}")
    lines.append(f"- **Started:** {report.get('started_at') or 'n/a'}")
    lines.append(f"- **Completed:** {report.get('completed_at', '')}")
    lines.append("")
    verdict = str(report.get("verdict", "failed")).upper()
    lines.append(f"**Verdict: {verdict}**")
    lines.append("")
    lines.append(str(report.get("verdict_summary", "")))
    lines.append("")
    lines.append("## Summary")
    lines.append(f"- Tests generated: {summary.get('tests_generated', 0)}")
    lines.append(f"- Tests rejected: {summary.get('tests_rejected', 0)}")
    lines.append(f"- Tests executed: {summary.get('tests_executed', 0)}")
    lines.append(f"- Passed: {summary.get('passed', 0)}")
    lines.append(f"- Failed: {summary.get('failed', 0)}")
    lines.append(
        f"- Compile success before repair: {summary.get('compile_success_before_repair', 0)}"
    )
    lines.append(
        f"- Compile success after repair: {summary.get('compile_success_after_repair', 0)}"
    )
    lines.append("")
    lines.append("## Tests")
    lines.append("")
    lines.append("| Test | Category | Status | Repair rounds | Message |")
    lines.append("| --- | --- | --- | --- | --- |")
    for test in report.get("tests") or []:
        lines.append(
            f"| {_md_cell(test.get('name'))} | {_md_cell(test.get('category'))} | "
            f"{_md_cell(test.get('status'))} | {_md_cell(test.get('repair_rounds'))} | "
            f"{_md_cell(test.get('message'))} |"
        )
    rejected = report.get("rejected") or []
    if rejected:
        lines.append("")
        lines.append("Rejected tests:")
        for item in rejected:
            lines.append(f"- {_md_cell(item.get('name'))}: {_md_cell(item.get('reason'))}")
    lines.append("")
    lines.append("## Coverage")
    coverage = report.get("coverage") or {}
    lines.append(f"- Status: {coverage.get('status', 'skipped')}")
    lines.append(f"- Line coverage: {_pct(coverage.get('line_coverage_pct'))}")
    lines.append(f"- Branch coverage: {_pct(coverage.get('branch_coverage_pct'))}")
    uncovered = coverage.get("uncovered_lines") or []
    if uncovered:
        lines.append(
            "- Uncovered lines: " + ", ".join(str(number) for number in uncovered)
        )
    if coverage.get("detail"):
        lines.append(f"- Detail: {_md_cell(coverage.get('detail'))}")
    lines.append("")
    lines.append("## Sanitizers")
    sanitizers = report.get("sanitizers") or {}
    lines.append(f"- Status: {sanitizers.get('status', 'skipped')}")
    if sanitizers.get("detail"):
        lines.append(f"- Detail: {_md_cell(sanitizers.get('detail'))}")
    lines.extend(_finding_lines(sanitizers.get("findings") or []))
    lines.append("")
    lines.append("## Static analysis")
    static = report.get("static") or {}
    lines.append(f"- Status: {static.get('status', 'skipped')}")
    if static.get("detail"):
        lines.append(f"- Detail: {_md_cell(static.get('detail'))}")
    lines.extend(_finding_lines(static.get("findings") or []))
    lines.append("")
    document = "\n".join(lines)
    # Final sweep: the report fields are already scrubbed, but re-scrub the whole
    # document so rendered Markdown can never leak host paths or secrets.
    return scrub_text(document, limit=None)


_EXECUTOR: ThreadPoolExecutor | None = None
_EXECUTOR_LOCK = threading.Lock()


def _get_executor() -> ThreadPoolExecutor:
    global _EXECUTOR
    with _EXECUTOR_LOCK:
        if _EXECUTOR is None:
            _EXECUTOR = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="verification-job"
            )
        return _EXECUTOR


def _run_worker(job_id: str) -> None:
    try:
        execute_job(job_id)
    except Exception:
        # execute_job persists failures itself; never let a worker die loudly.
        pass


def submit_job(job_id: str) -> None:
    """Queue a job on the single-worker executor (jobs run one at a time)."""
    _get_executor().submit(_run_worker, job_id)
