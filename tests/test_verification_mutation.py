from fastapi.testclient import TestClient

from app.main import app
from app.schemas_verification import GeneratedTest, TestResult, TestSuite
from app.verification import fixtures, job_store, mutation, runner


def _isolated_store(monkeypatch, tmp_path):
    db_path = tmp_path / "mutation_test.db"
    monkeypatch.setenv("VERIFICATION_DB_PATH", str(db_path))
    job_store._STORE = None
    return job_store.get_store()


def test_generate_mutants_covers_all_operators_and_excludes_non_code():
    source = """
#define IGNORED_CONST 99 + 1
int outside(int x) { return x + 42; }

int target(int a, int b) {
    // comment: a - b && a == 0
    /* block: a * b || a < 5 */
    const char* s = "a + b < 10 && 1";
    if (a > 0 && b <= 10) {
        return a + b * 2;
    }
    return 0;
}
"""
    mutants = mutation.generate_mutants(source, "target")
    operators = {m.operator for m in mutants}
    assert operators == {"arithmetic", "relational", "logical", "constant"}

    # Never mutate outside target, or inside comments/strings/#define
    for m in mutants:
        assert "#define IGNORED_CONST 99 + 1" in m.mutated_source
        assert "int outside(int x) { return x + 42; }" in m.mutated_source
        assert "// comment: a - b && a == 0" in m.mutated_source
        assert "/* block: a * b || a < 5 */" in m.mutated_source
        assert '"a + b < 10 && 1"' in m.mutated_source

    # Deterministic order on repeated calls
    mutants_again = mutation.generate_mutants(source, "target")
    assert [m.diff for m in mutants] == [m.diff for m in mutants_again]


def test_generate_mutants_caps_at_30():
    expr = " + ".join(["x"] * 40)
    source = f"int big(int x) {{\n    return {expr};\n}}\n"
    mutants = mutation.generate_mutants(source, "big")
    assert len(mutants) == 30


def test_score_arithmetic_and_denominator_exclusions():
    # 3 killed, 1 survived, 2 timeout, 1 compile_error -> 3 / (3 + 1) = 75.0%
    assert mutation.compute_mutation_score(3, 1) == 75.0
    # 0 killed, 0 survived (e.g. only timeouts/compile errors) -> None
    assert mutation.compute_mutation_score(0, 0) is None

    assert (
        mutation.classify_mutant_results([TestResult(name="t1", status="compile_error")])
        == "compile_error"
    )
    assert (
        mutation.classify_mutant_results([TestResult(name="t1", status="timeout")])
        == "timeout"
    )
    assert (
        mutation.classify_mutant_results(
            [TestResult(name="t1", status="pass"), TestResult(name="t2", status="fail")]
        )
        == "killed"
    )
    assert (
        mutation.classify_mutant_results([TestResult(name="t1", status="pass")])
        == "survived"
    )


def test_execute_mutation_suite_on_calculator_add_known_outcome():
    # add(a, b) returns a + b; mutant turns + into -.
    # Test add(2, 3) == 5 kills (2 - 3 == -1 != 5); checked-in fixture stays untouched.
    original_source = fixtures.resolve_function("calculator", "add")["source"]
    suite = TestSuite(
        target_function="add",
        tests=[
            GeneratedTest(
                name="test_add_positive",
                category="functional",
                intent="Check 2 + 3 == 5",
                code="EXPECT_EQ(add(2, 3), 5);",
            )
        ],
    )
    result = mutation.execute_mutation_suite(
        fixture="calculator",
        function="add",
        suite=suite,
    )
    assert result["total_mutants"] >= 1
    assert result["killed"] >= 1
    assert result["mutation_score_pct"] == mutation.compute_mutation_score(
        result["killed"], result["survived"]
    )
    assert fixtures.resolve_function("calculator", "add")["source"] == original_source


def test_mutation_api_rejects_non_fixture_and_incomplete_runs(monkeypatch, tmp_path):
    store = _isolated_store(monkeypatch, tmp_path)
    client = TestClient(app)

    # Non-fixture rejected with 403
    bad_job = store.create_job("uploaded_repo_not_allowed", "foo")
    store.update_job(bad_job["id"], status="succeeded", result={"verdict": "passed", "tests": []})
    res = client.post(f"/verification/runs/{bad_job['id']}/mutations")
    assert res.status_code == 403

    # Incomplete verification run rejected with 409
    queued_job = store.create_job("calculator", "add")
    res2 = client.post(f"/verification/runs/{queued_job['id']}/mutations")
    assert res2.status_code == 409

    # Unknown job rejected with 404
    res3 = client.post("/verification/runs/11111111-1111-4111-8111-111111111111/mutations")
    assert res3.status_code == 404


def test_legacy_run_without_test_code_rejected_with_409(monkeypatch, tmp_path):
    store = _isolated_store(monkeypatch, tmp_path)
    legacy_job = store.create_job("calculator", "add")
    store.update_job(
        legacy_job["id"],
        status="succeeded",
        result={
            "verdict": "passed",
            "tests": [
                {
                    "name": "test_add_legacy",
                    "category": "functional",
                    "intent": "Add two numbers",
                    "status": "pass",
                    "message": "",
                    "repair_rounds": 0,
                }
            ],
        },
    )
    client = TestClient(app)
    res = client.post(f"/verification/runs/{legacy_job['id']}/mutations")
    assert res.status_code == 409
    assert "predates test-code storage" in res.json()["detail"]


def test_runner_persists_code_and_mutation_accepts_it(monkeypatch, tmp_path):
    store = _isolated_store(monkeypatch, tmp_path)
    vjob = store.create_job(
        "calculator",
        "add",
        {"coverage": False, "sanitizers": False, "static": False},
    )

    monkeypatch.setattr(
        runner,
        "generate_suite",
        lambda *_args, **_kwargs: TestSuite(
            target_function="add",
            tests=[
                GeneratedTest(
                    name="test_add_runner",
                    category="functional",
                    intent="Check 2 + 3 == 5",
                    code="EXPECT_EQ(add(2, 3), 5);",
                )
            ],
        ),
    )

    runner.execute_job(vjob["id"], complete=lambda *_a, **_kw: "{}", store=store)
    completed = store.get_job(vjob["id"])
    assert completed is not None
    assert completed["status"] == "succeeded"
    assert completed["result"]["tests"][0]["code"] == "EXPECT_EQ(add(2, 3), 5);"

    # Prevent background thread race; verify API accepts (202) and run_mutation_job kills mutant
    monkeypatch.setattr(mutation, "submit_mutation_job", lambda _mid: None)
    client = TestClient(app)
    res = client.post(f"/verification/runs/{vjob['id']}/mutations")
    assert res.status_code == 202
    mutation_id = res.json()["data"]["mutation_id"]

    mutation.run_mutation_job(mutation_id, store=store)
    mjob = store.get_mutation_job(mutation_id)
    assert mjob is not None
    assert mjob["status"] == "succeeded"
    assert mjob["result"]["killed"] >= 1
