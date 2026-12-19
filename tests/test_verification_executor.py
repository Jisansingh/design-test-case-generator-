from unittest.mock import patch

from app.schemas_verification import GeneratedTest, TestSuite as VerificationTestSuite
from app.verification.executor import compile_and_run


FIXTURES = __import__("pathlib").Path(__file__).resolve().parents[1] / "benchmarks" / "fixtures" / "calculator"


def suite(*tests):
    return VerificationTestSuite(
        target_function="add",
        tests=[
            GeneratedTest(name=name, category="functional", intent=name, code=code)
            for name, code in tests
        ],
    )


def run(test_suite, **kwargs):
    return compile_and_run(
        test_suite,
        [FIXTURES / "calculator.cpp"],
        [FIXTURES],
        "calculator.h",
        **kwargs,
    )


def test_pass_and_fail_results_keep_suite_order():
    results = run(
        suite(
            ("first", "EXPECT_EQ(add(2, 3), 5);") ,
            ("second", "EXPECT_EQ(add(2, 3), 6);") ,
            ("third", "EXPECT_TRUE(add(-2, 2) == 0);") ,
        )
    )

    assert [r.name for r in results] == ["first", "second", "third"]
    assert [r.status for r in results] == ["pass", "fail", "pass"]


def test_unhandled_test_exception_is_reported_as_crash_not_raised():
    results = run(suite(("throws", 'throw std::runtime_error("boom");')))

    assert len(results) == 1
    assert results[0].status == "crash"
    assert "boom" in results[0].message


def test_runtime_timeout_is_reported_without_hanging():
    results = run(
        suite(("before timeout", "EXPECT_EQ(add(1, 2), 3);"), ("hang", "while (true) {}")),
        run_timeout_s=1.5,
    )

    assert [r.name for r in results] == ["before timeout", "hang"]
    assert [r.status for r in results] == ["pass", "timeout"]


def test_compile_error_returns_one_result_per_test():
    results = run(
        suite(("bad one", "this is not valid C++;"), ("bad two", "EXPECT_TRUE(true);"))
    )

    assert [r.name for r in results] == ["bad one", "bad two"]
    assert [r.status for r in results] == ["compile_error", "compile_error"]
    assert results[0].message
    assert len(results[0].message) <= 4096


def test_header_path_traversal_is_rejected_before_compilation():
    with patch("app.verification.executor.subprocess.run") as run_subprocess:
        results = compile_and_run(
            suite(("safe test", "EXPECT_TRUE(true);")),
            [FIXTURES / "calculator.cpp"],
            [FIXTURES],
            "../README.md",
        )

    assert len(results) == 1
    assert results[0].status == "compile_error"
    assert "header_include" in results[0].message
    run_subprocess.assert_not_called()
