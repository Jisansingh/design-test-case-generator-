from fastapi.testclient import TestClient

from app.main import app
from app.schemas_verification import GeneratedTest, TestResult
from app.verification import job_store, runner


def _isolated_store(monkeypatch, tmp_path):
    db_path = tmp_path / "verification_test.db"
    monkeypatch.setenv("VERIFICATION_DB_PATH", str(db_path))
    job_store._STORE = None
    return job_store.get_store()


def test_build_report_includes_generated_test_code():
    test = GeneratedTest(
        name="test_add_basic",
        category="functional",
        intent="Verify basic addition",
        code="TEST(Calculator, AddBasic) { EXPECT_EQ(add(2, 3), 5); }",
    )
    report = runner.build_report(
        job_id="11111111-1111-4111-8111-111111111111",
        fixture="calculator",
        function="add",
        model="openai/gpt-oss-20b",
        options={"coverage": True, "sanitizers": True, "static": True},
        created_at="2026-12-21T00:00:00.000Z",
        started_at="2026-12-21T00:00:01.000Z",
        completed_at="2026-12-21T00:00:02.000Z",
        tests=[test],
        rejected={},
        results={"test_add_basic": TestResult(name="test_add_basic", status="pass")},
        repair_rounds={},
        compile_success_before_repair=1,
        compile_success_after_repair=1,
        coverage={"status": "ok", "line_coverage_pct": 100.0, "branch_coverage_pct": None},
        sanitizers={"status": "ok", "findings": []},
        static={"status": "unavailable", "findings": []},
    )
    assert len(report["tests"]) == 1
    assert report["tests"][0]["code"] == test.code


def test_list_runs_includes_verdict_and_line_coverage(monkeypatch, tmp_path):
    store = _isolated_store(monkeypatch, tmp_path)
    completed = store.create_job("calculator", "add")
    store.update_job(
        completed["id"],
        status="succeeded",
        completed_at="2026-12-21T00:00:05.000Z",
        result={
            "verdict": "passed",
            "coverage": {"status": "ok", "line_coverage_pct": 87.5},
        },
    )
    queued = store.create_job("string_utils", "trim")

    client = TestClient(app)
    res = client.get("/verification/runs")
    assert res.status_code == 200
    items = {item["id"]: item for item in res.json()["data"]}

    assert items[completed["id"]]["verdict"] == "passed"
    assert items[completed["id"]]["line_coverage_pct"] == 87.5
    assert items[queued["id"]]["verdict"] is None
    assert items[queued["id"]]["line_coverage_pct"] is None


def test_inventory_includes_per_function_history_and_explicit_nulls(monkeypatch, tmp_path):
    store = _isolated_store(monkeypatch, tmp_path)
    job = store.create_job("calculator", "add")
    store.update_job(
        job["id"],
        status="succeeded",
        completed_at="2026-12-21T00:01:00.000Z",
        result={
            "verdict": "passed",
            "coverage": {"status": "ok", "line_coverage_pct": 100.0},
        },
    )

    client = TestClient(app)
    res = client.get("/verification/inventory", params={"fixture": "calculator"})
    assert res.status_code == 200
    by_name = {fn["name"]: fn for fn in res.json()["data"]["functions"]}

    assert by_name["add"]["last_run_id"] == job["id"]
    assert by_name["add"]["last_run_at"] == "2026-12-21T00:01:00.000Z"
    assert by_name["add"]["last_run_status"] == "succeeded"
    assert by_name["add"]["verdict"] == "passed"
    assert by_name["add"]["line_coverage_pct"] == 100.0

    # Other functions in the same fixture have explicit nulls
    other_name = next(name for name in by_name if name != "add")
    assert by_name[other_name]["last_run_id"] is None
    assert by_name[other_name]["last_run_at"] is None
    assert by_name[other_name]["last_run_status"] is None
    assert by_name[other_name]["verdict"] is None
    assert by_name[other_name]["line_coverage_pct"] is None


def test_verification_config_returns_truthful_runtime_settings(monkeypatch):
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_super_secret_should_never_leak")

    client = TestClient(app)
    res = client.get("/verification/config")
    assert res.status_code == 200
    payload = res.json()["data"]

    assert payload["model"] == "openai/gpt-oss-20b"
    assert payload["default_language"] == "cpp"
    assert payload["execution_boundary"] == "trusted_fixtures_only"
    assert "calculator" in payload["trusted_fixtures"]
    assert "date_utils" in payload["trusted_fixtures"]
    assert "encoding_utils" in payload["trusted_fixtures"]
    assert "string_utils" in payload["trusted_fixtures"]
    assert isinstance(payload["static_analysis_available"], bool)
    assert isinstance(payload["coverage_available"], bool)
    assert isinstance(payload["sanitizers_available"], bool)
    assert "gsk_super_secret_should_never_leak" not in res.text
