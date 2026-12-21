"""Deterministic mutation testing engine for trusted C/C++ fixtures.

Mutants are generated solely inside the target function's body in a trusted
checked-in fixture, never inside comments, string/char literals, or
preprocessor lines. Each mutant is written to a fresh temporary directory and
executed against the fixed test suite from a completed verification run.
"""

from __future__ import annotations

import re
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.schemas_verification import GeneratedTest, TestSuite
from app.verification import executor, fixtures, job_store, runner

MAX_MUTANTS_PER_FUNCTION = 30

_TOKEN_PATTERN = re.compile(
    r"(?P<logical>&&|\|\|)"
    r"|(?P<relational><=|>=|==|!=|(?<!<)<(?!=|<)|(?<![->])>(?!=|>))"
    r"|(?P<arithmetic>\+\+|--|\+=|-=|\*=|/=|%=|\+|-|\*|/|%)"
    r"|(?P<constant>(?<![\w.])\d+(?![\w.]))"
)

_LOGICAL_SWAPS = {"&&": "||", "||": "&&"}
_RELATIONAL_SWAPS = {
    "<": "<=",
    "<=": "<",
    ">": ">=",
    ">=": ">",
    "==": "!=",
    "!=": "==",
}
_ARITHMETIC_SWAPS = {
    "+": "-",
    "-": "+",
    "*": "/",
    "/": "*",
    "%": "/",
}
_UNARY_MINUS_PRECEDERS = ("=", "(", ",", "[", ":", "?", "return")


@dataclass(frozen=True)
class MutantSpec:
    id: int
    operator: str
    line: int
    original: str
    mutated: str
    diff: str
    mutated_source: str


def _utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def find_function_body_span(source: str, function_name: str) -> tuple[int, int] | None:
    """Return (body_start, body_end) byte offsets inside ``source`` for ``function_name``."""
    masked = fixtures._mask_non_code(source)
    for match in fixtures._NAME_PAREN.finditer(masked):
        if match.group("name") != function_name:
            continue
        paren_open = match.end() - 1
        paren_close = fixtures._match_paren(masked, paren_open)
        if paren_close < 0:
            continue
        qualifiers = fixtures._QUALIFIERS.match(masked, paren_close + 1)
        if qualifiers is None:
            continue
        opening = qualifiers.end() - 1
        closing = fixtures._block_end(masked, opening)
        if closing < 0:
            continue
        return opening + 1, closing
    return None


def _line_at(source: str, offset: int) -> int:
    return source.count("\n", 0, offset) + 1


def _line_text(source: str, offset: int) -> str:
    start = source.rfind("\n", 0, offset)
    start = 0 if start < 0 else start + 1
    end = source.find("\n", offset)
    end = len(source) if end < 0 else end
    return source[start:end].strip()


def _looks_like_unary_minus(masked: str, start: int) -> bool:
    before = masked[:start].rstrip()
    if not before:
        return True
    return any(before.endswith(tok) for tok in _UNARY_MINUS_PRECEDERS)


def generate_mutants(
    source: str,
    function_name: str,
    *,
    max_mutants: int = MAX_MUTANTS_PER_FUNCTION,
) -> list[MutantSpec]:
    """Generate deterministic single-site mutants inside ``function_name``'s body."""
    span = find_function_body_span(source, function_name)
    if span is None:
        return []
    body_start, body_end = span
    masked = fixtures._mask_non_code(source)
    mutants: list[MutantSpec] = []

    def add_mutant(start: int, end: int, operator: str, replacement: str) -> bool:
        if len(mutants) >= max_mutants:
            return False
        mutated_source = source[:start] + replacement + source[end:]
        line = _line_at(source, start)
        orig_line = _line_text(source, start)
        mut_line = _line_text(mutated_source, start)
        mutants.append(
            MutantSpec(
                id=len(mutants) + 1,
                operator=operator,
                line=line,
                original=orig_line,
                mutated=mut_line,
                diff=f"{orig_line} -> {mut_line}",
                mutated_source=mutated_source,
            )
        )
        return len(mutants) < max_mutants

    for match in _TOKEN_PATTERN.finditer(masked, body_start, body_end):
        if len(mutants) >= max_mutants:
            break
        start, end = match.span()
        token = match.group(0)
        kind = match.lastgroup

        if kind == "logical":
            repl = _LOGICAL_SWAPS.get(token)
            if repl and not add_mutant(start, end, "logical", repl):
                break
        elif kind == "relational":
            repl = _RELATIONAL_SWAPS.get(token)
            if repl and not add_mutant(start, end, "relational", repl):
                break
        elif kind == "arithmetic":
            if token in {"++", "--", "+=", "-=", "*=", "/=", "%="}:
                continue
            if token == "-" and _looks_like_unary_minus(masked, start):
                continue
            repl = _ARITHMETIC_SWAPS.get(token)
            if repl and not add_mutant(start, end, "arithmetic", repl):
                break
        elif kind == "constant":
            value = int(token)
            if value == 0:
                if not add_mutant(start, end, "constant", "1"):
                    break
            else:
                if not add_mutant(start, end, "constant", str(value + 1)):
                    break
                if not add_mutant(start, end, "constant", "0"):
                    break

    return mutants


def compute_mutation_score(killed: int, survived: int) -> float | None:
    """Return killed / (killed + survived) * 100, or None when denominator is 0."""
    denominator = killed + survived
    if denominator <= 0:
        return None
    return round((killed / denominator) * 100.0, 1)


def classify_mutant_results(results: list) -> str:
    """Classify one mutant execution into killed, survived, timeout, or compile_error."""
    statuses = {res.status for res in results}
    if "compile_error" in statuses:
        return "compile_error"
    if "timeout" in statuses:
        return "timeout"
    if "fail" in statuses or "crash" in statuses:
        return "killed"
    return "survived"


_MISSING_CODE_DETAIL = (
    "This run predates test-code storage or has no runnable tests with source code; "
    "re-run verification to enable mutation."
)


def _extract_runnable_suite(job: dict) -> TestSuite:
    result = job.get("result")
    if job.get("status") != "succeeded" or not isinstance(result, dict):
        raise ValueError("Verification run must succeed before running mutation testing")
    tests: list[GeneratedTest] = []
    for row in result.get("tests") or []:
        if not isinstance(row, dict):
            continue
        if row.get("status") not in {"pass", "fail", "crash", "timeout"}:
            continue
        code = (row.get("code") or "").strip()
        if not code:
            continue
        tests.append(
            GeneratedTest(
                name=row["name"],
                category=row.get("category") or "functional",
                intent=row.get("intent") or "Regression test",
                code=code,
            )
        )
    if not tests:
        raise ValueError(_MISSING_CODE_DETAIL)
    return TestSuite(target_function=job["function"], tests=tests)


def execute_mutation_suite(
    *,
    fixture: str,
    function: str,
    suite: TestSuite,
    compile_timeout_s: float = 20,
    run_timeout_s: float = 10,
) -> dict:
    """Run deterministic mutants for ``fixture::function`` against ``suite``."""
    context = fixtures.resolve_function(fixture, function)
    source_text = context["source"]
    header_text = context["header"]
    file_label = context["meta"]["file"]
    mutants = generate_mutants(source_text, function)

    killed = survived = timeout_count = compile_error_count = 0
    survivors: list[dict] = []

    for mutant in mutants:
        with tempfile.TemporaryDirectory(prefix="ai-test-mutation-") as temp:
            work = Path(temp)
            temp_cpp = work / f"{fixture}.cpp"
            temp_h = work / f"{fixture}.h"
            temp_h.write_text(header_text, encoding="utf-8")
            temp_cpp.write_text(mutant.mutated_source, encoding="utf-8")
            results = executor.compile_and_run(
                suite,
                [temp_cpp],
                [work],
                f"{fixture}.h",
                compile_timeout_s=compile_timeout_s,
                run_timeout_s=run_timeout_s,
                _trusted_temp_root=work,
            )
        outcome = classify_mutant_results(results)
        if outcome == "killed":
            killed += 1
        elif outcome == "survived":
            survived += 1
            survivors.append(
                {
                    "id": mutant.id,
                    "operator": mutant.operator,
                    "file": runner.scrub_text(file_label, limit=200),
                    "line": mutant.line,
                    "original": runner.scrub_text(mutant.original, limit=300),
                    "mutated": runner.scrub_text(mutant.mutated, limit=300),
                    "diff": runner.scrub_text(mutant.diff, limit=500),
                }
            )
        elif outcome == "timeout":
            timeout_count += 1
        else:
            compile_error_count += 1

    return {
        "fixture": fixture,
        "function": function,
        "total_mutants": len(mutants),
        "killed": killed,
        "survived": survived,
        "timeout": timeout_count,
        "compile_error": compile_error_count,
        "mutation_score_pct": compute_mutation_score(killed, survived),
        "survivors": survivors,
    }


def run_mutation_job(
    mutation_id: str, store: job_store.JobStore | None = None
) -> None:
    store = store or job_store.get_store()
    mjob = store.get_mutation_job(mutation_id)
    if mjob is None:
        return
    started_at = _utc_now()
    store.update_mutation_job(
        mutation_id, status="running", started_at=started_at
    )
    try:
        vjob = store.get_job(mjob["run_id"])
        if vjob is None:
            raise ValueError("Parent verification job not found")
        suite = _extract_runnable_suite(vjob)
        result = execute_mutation_suite(
            fixture=mjob["fixture"],
            function=mjob["function"],
            suite=suite,
        )
        result["mutation_id"] = mutation_id
        result["run_id"] = mjob["run_id"]
        store.update_mutation_job(
            mutation_id,
            status="succeeded",
            completed_at=_utc_now(),
            result=result,
        )
    except Exception as exc:
        store.update_mutation_job(
            mutation_id,
            status="failed",
            completed_at=_utc_now(),
            error=runner.scrub_text(str(exc), limit=1000) or "Mutation run failed",
        )


def submit_mutation_job(mutation_id: str) -> None:
    thread = threading.Thread(
        target=run_mutation_job,
        args=(mutation_id,),
        daemon=True,
        name=f"mutation-{mutation_id[:8]}",
    )
    thread.start()
