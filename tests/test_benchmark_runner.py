"""Tests for the honest benchmark runner tooling (dry-run and scoring only).

These tests never call an LLM and never include seeded-bug hints. Live
benchmark execution is JS's responsibility.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from app.verification import fixtures, job_store
from app.verification.generation import generate_suite

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("run_benchmark", ROOT / "scripts" / "run_benchmark.py")
run_benchmark = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
sys.modules[_SPEC.name] = run_benchmark
_SPEC.loader.exec_module(run_benchmark)


def _isolated_store(tmp_path):
    return job_store.JobStore(tmp_path / "benchmark-test.db")


def test_fake_complete_produces_schema_valid_suites_for_every_allowlisted_function():
    targets = [
        (item["name"], function_name)
        for item in fixtures.list_fixtures()
        for function_name in item["functions"]
    ]
    assert len(targets) >= 2
    for fixture_name, function_name in targets:
        context = fixtures.resolve_function(fixture_name, function_name)
        suite = generate_suite(
            run_benchmark.fake_complete,
            function_name=context["function"],
            signature=context["signature"],
            function_source=context["function_source"],
            header_context=context["header"],
        )
        assert suite.target_function == function_name
        assert 5 <= len(suite.tests) <= 8
        assert {"functional", "edge_case", "invalid"}.issubset(
            {test.category for test in suite.tests}
        )


def test_fixture_inventory_has_22_functions_across_4_fixtures():
    inventory = {item["name"]: set(item["functions"]) for item in fixtures.list_fixtures()}
    assert inventory == {
        "calculator": {"add", "subtract", "multiply", "divide", "factorial", "is_prime", "clamp"},
        "date_utils": {"is_leap_year", "days_in_month", "is_valid_date", "day_of_year", "weekday"},
        "encoding_utils": {
            "caesar_cipher", "run_length_encode", "hex_encode", "fnv1a_hash", "is_valid_parentheses"
        },
        "string_utils": {"reverse_string", "count_vowels", "is_palindrome", "trim", "starts_with"},
    }
    assert sum(len(functions) for functions in inventory.values()) == 22
    for fixture_name, functions in inventory.items():
        for function_name in functions:
            context = fixtures.resolve_function(fixture_name, function_name)
            assert context["signature"]


def test_seeded_fix_anchors_apply_exactly_once_in_fixture_sources():
    assert {
        fixture_name: sum(len(fixes) for fixes in functions.values())
        for fixture_name, functions in run_benchmark.SEEDED_FIXES.items()
    } == {"date_utils": 1, "encoding_utils": 1, "string_utils": 3}
    for fixture_name, functions in run_benchmark.SEEDED_FIXES.items():
        for function_name, fixes in functions.items():
            context = fixtures.resolve_function(fixture_name, function_name)
            for fix in fixes:
                assert context["source"].count(fix.old) == 1, fix.bug_id


def test_score_seeded_bugs_detects_only_differential_failures():
    fix = run_benchmark.SeededFix("synthetic::bug_1", "value + 1", "value + 2")
    source = "int shifted(int value) {\n    return value + 1;\n}\n"
    header = "int shifted(int value);\n"
    suite = run_benchmark.TestSuite.model_validate(
        {
            "target_function": "shifted",
            "tests": [
                {"name": "catches", "category": "functional", "intent": "x", "code": "EXPECT_EQ(1, 3);"},
                {"name": "misses", "category": "edge_case", "intent": "y", "code": "EXPECT_EQ(1, 1);"},
            ],
        }
    )

    def variant_with_catch(source_text, header_text, test_suite):
        if "value + 2" in source_text:
            return ["pass", "pass"]
        return ["fail", "pass"]

    result = run_benchmark.score_seeded_bugs(
        fixture="synthetic",
        function="shifted",
        suite=suite,
        fixes=(fix,),
        source=source,
        header=header,
        run_variant=variant_with_catch,
    )
    assert result["status"] == "ok"
    assert result["total"] == 1
    assert result["caught"] == 1
    assert result["bugs"][0]["catching_tests"] == ["catches"]

    def variant_everything_passes(source_text, header_text, test_suite):
        return ["pass", "pass"]

    missed = run_benchmark.score_seeded_bugs(
        fixture="synthetic",
        function="shifted",
        suite=suite,
        fixes=(fix,),
        source=source,
        header=header,
        run_variant=variant_everything_passes,
    )
    assert missed["caught"] == 0
    assert missed["bugs"][0]["caught"] is False


def test_score_seeded_bugs_handles_missing_anchor_and_no_runnable_tests():
    fix = run_benchmark.SeededFix("synthetic::bug_1", "missing text", "fixed text")
    suite = run_benchmark.TestSuite.model_validate(
        {
            "target_function": "shifted",
            "tests": [
                {"name": "t", "category": "functional", "intent": "x", "code": "EXPECT_EQ(1, 1);"},
            ],
        }
    )

    def never_called(*_args):
        raise AssertionError("variant runner should not be called for a missing anchor")

    broken = run_benchmark.score_seeded_bugs(
        fixture="synthetic",
        function="shifted",
        suite=suite,
        fixes=(fix,),
        source="int shifted(int value) {\n    return value;\n}\n",
        header="int shifted(int value);\n",
        run_variant=never_called,
    )
    assert broken["status"] == "error"
    assert broken["caught"] == 0
    assert "anchor" in broken["bugs"][0]["error"]

    skipped = run_benchmark.score_seeded_bugs(
        fixture="synthetic",
        function="shifted",
        suite=None,
        fixes=(fix,),
    )
    assert skipped["status"] == "skipped"
    assert skipped["total"] == 1
    assert skipped["caught"] == 0

    none = run_benchmark.score_seeded_bugs(
        fixture="synthetic", function="other", suite=suite, fixes=()
    )
    assert none == {"status": "none", "total": 0, "caught": 0, "bugs": []}


def test_summarize_result_derives_rates_repairs_and_status_counts():
    result = {
        "summary": {
            "tests_generated": 5,
            "tests_rejected": 1,
            "tests_executed": 3,
            "passed": 2,
            "failed": 2,
            "compile_success_before_repair": 3,
            "compile_success_after_repair": 4,
        },
        "tests": [
            {"name": "a", "status": "pass", "repair_rounds": 0},
            {"name": "b", "status": "fail", "repair_rounds": 1},
            {"name": "c", "status": "pass", "repair_rounds": 0},
            {"name": "d", "status": "compile_error", "repair_rounds": 3},
            {"name": "e", "status": "rejected", "repair_rounds": 0},
        ],
        "rejected": [{"name": "e", "reason": "rejected as vacuous"}],
        "verdict": "failed",
        "verdict_summary": "FAILED: 1 failed, 1 crashed/timed out, 1 compile error; 0 sanitizer findings.",
        "coverage": {
            "status": "ok",
            "line_coverage_pct": 80.0,
            "branch_coverage_pct": 50.0,
            "uncovered_lines": [4],
            "detail": "gcov",
        },
        "sanitizers": {"status": "clean", "findings": [], "detail": "clean"},
        "static": {
            "status": "unavailable",
            "findings": [{"kind": "static", "severity": "low", "message": "cppcheck not installed"}],
            "detail": "cppcheck not installed",
        },
    }
    summary = run_benchmark._summarize_result(result)
    assert summary["generated_tests"] == 5
    assert summary["rejected_tests"] == 1
    compile_info = summary["compile"]
    assert compile_info["denominator"] == 4
    assert compile_info["first_try_success"] == 3
    assert compile_info["after_repair_success"] == 4
    assert compile_info["first_try_rate_pct"] == 75.0
    assert compile_info["after_repair_rate_pct"] == 100.0
    assert compile_info["repair_rounds_total"] == 4
    assert compile_info["repair_rounds_by_test"] == {"b": 1, "d": 3}
    assert summary["pass_fail"]["status_counts"] == {
        "pass": 2,
        "fail": 1,
        "compile_error": 1,
        "rejected": 1,
    }
    assert summary["coverage"]["line_coverage_pct"] == 80.0
    assert summary["static"]["finding_count"] == 1


def test_run_target_dry_run_calculator_add_end_to_end(tmp_path):
    store = _isolated_store(tmp_path)
    captured: list[str] = []

    def capturing_fake(system: str, user: str) -> str:
        captured.append(system + "\n" + user)
        return run_benchmark.fake_complete(system, user)

    row = run_benchmark.run_target(
        store,
        "calculator",
        "add",
        mode="dry-run",
        complete=capturing_fake,
        date="2026-12-26",
        model="fake-deterministic (no LLM; dry-run only)",
        temperature=None,
    )
    assert row["status"] == "succeeded"
    assert row["fixture"] == "calculator" and row["function"] == "add"
    assert row["generated_tests"] == 5
    assert row["compile"]["denominator"] == 5
    assert row["compile"]["first_try_success"] == 4
    assert row["compile"]["after_repair_success"] == 5
    assert row["compile"]["first_try_rate_pct"] == 80.0
    assert row["compile"]["after_repair_rate_pct"] == 100.0
    assert row["compile"]["repair_rounds_total"] == 1
    assert row["compile"]["repair_rounds_by_test"] == {"compile error probe": 1}
    assert row["pass_fail"]["passed"] == 5
    assert row["pass_fail"]["failed"] == 0
    assert row["verdict"] == "passed"
    assert row["coverage"]["status"] in {"ok", "unavailable"}
    if row["coverage"]["status"] == "ok":
        assert row["coverage"]["line_coverage_pct"] is not None
    assert row["mutation"]["status"] == "ok"
    assert row["mutation"]["total_mutants"] >= 1
    assert row["mutation"]["killed"] + row["mutation"]["survived"] >= 1
    assert row["seeded_bugs"] == {"status": "none", "total": 0, "caught": 0, "bugs": []}
    assert row["api_cost"] == "not measured"
    assert row["model"] == "fake-deterministic (no LLM; dry-run only)"
    assert row["temperature"] is None
    assert row["date"] == "2026-12-26"
    assert row["runtime_s"]["total"] > 0
    assert row["raw"]["verification_result"]["summary"]["tests_generated"] == 5
    assert captured, "fake completion should have been called"
    for prompt in captured:
        assert "seeded" not in prompt.lower()
        assert "SEEDED_BUGS" not in prompt


def test_run_target_records_generation_failure_honestly(tmp_path):
    store = _isolated_store(tmp_path)

    def failing_complete(_system: str, _user: str) -> str:
        raise RuntimeError("synthetic generation outage")

    row = run_benchmark.run_target(
        store,
        "calculator",
        "add",
        mode="dry-run",
        complete=failing_complete,
        date="2026-12-26",
        model="fake-deterministic (no LLM; dry-run only)",
        temperature=None,
    )
    assert row["status"] == "failed"
    assert "synthetic generation outage" in (row["error"] or "")
    assert row["generated_tests"] == 0
    assert row["verdict"] is None
    assert row["mutation"]["status"] == "skipped"
    assert row["seeded_bugs"]["status"] == "none"
    assert row["raw"]["verification_result"] is None


def test_render_markdown_watermarks_dry_run_and_states_sample_size():
    base = {
        "generated_at": "2026-12-26T00:00:00.000Z",
        "date": "2026-12-26",
        "git": {"branch": "v2-verification", "head": "fced85a"},
        "tools": {"g++": True},
        "results": [],
    }
    dry = {
        **base,
        "mode": "dry-run",
        "dry_run": True,
        "llm": {
            "model": "fake-deterministic (no LLM; dry-run only)",
            "temperature": None,
            "reasoning_effort": None,
            "max_completion_tokens": None,
        },
    }
    dry_md = run_benchmark.render_markdown(dry, "dry.json")
    assert "DRY RUN" in dry_md
    assert "NOT BENCHMARK RESULTS" in dry_md
    assert "n=1" in dry_md
    assert "not measured" in dry_md

    live = {
        **base,
        "mode": "live",
        "dry_run": False,
        "llm": {
            "model": "openai/gpt-oss-20b",
            "temperature": 0.2,
            "reasoning_effort": "low",
            "max_completion_tokens": 2048,
        },
    }
    live_md = run_benchmark.render_markdown(live, "live.json")
    assert "DRY RUN" not in live_md
    assert "openai/gpt-oss-20b" in live_md
    assert "0.2" in live_md
    assert "n=1" in live_md


def test_write_outputs_separates_dry_run_and_live_files(tmp_path):
    document = {
        "mode": "dry-run",
        "dry_run": True,
        "llm": {},
        "git": {},
        "tools": {},
        "results": [],
    }
    json_path, md_path = run_benchmark.write_outputs(document, output_dir=tmp_path)
    assert json_path.parent == tmp_path / "dry-run"
    assert md_path.parent == tmp_path / "dry-run"
    assert json_path.name.startswith("benchmark-dry-run-")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["dry_run"] is True
    assert payload["result_files"]["json"].endswith(json_path.name)
    assert "DRY RUN" in md_path.read_text(encoding="utf-8")

    live_document = {**document, "mode": "live", "dry_run": False}
    live_json, _live_md = run_benchmark.write_outputs(live_document, output_dir=tmp_path)
    assert live_json.parent == tmp_path
    assert live_json.name.startswith("benchmark-live-")


def test_live_mode_refuses_without_api_key_before_running(monkeypatch, tmp_path):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(run_benchmark, "load_dotenv", lambda *_a, **_kw: None)

    def must_not_run(*_args, **_kwargs):
        raise AssertionError("live benchmark must not run without an API key")

    monkeypatch.setattr(run_benchmark, "run_benchmark", must_not_run)
    code = run_benchmark.main(["--mode", "live", "--output-dir", str(tmp_path)])
    assert code == 2
