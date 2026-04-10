from __future__ import annotations

from lean_migrate.env.grader import (
    build_lean_sample_checks,
    clamp_open_unit,
    run_candidate_tests,
)
from lean_migrate.env.tasks import get_task, list_tasks


def test_list_tasks() -> None:
    tasks = list_tasks()

    assert {task["task_id"] for task in tasks} == {
        "rbac_auth",
        "pricing_engine",
        "payment_saga",
    }
    assert all(task["num_functions"] > 0 for task in tasks)


def test_sample_checks_for_rbac_find_role() -> None:
    task = get_task("rbac_auth")
    function_spec = task.get_function("findRole")
    assert function_spec is not None

    checks = build_lean_sample_checks(task, function_spec)
    assert len(checks) == 10
    assert all("example :" in check for check in checks)


def test_proof_only_function_skips_sample_checks() -> None:
    task = get_task("payment_saga")
    function_spec = task.get_function("no_double_charge_proof")
    assert function_spec is not None

    checks = build_lean_sample_checks(task, function_spec)
    assert checks == []


def test_run_tests_for_python_candidate() -> None:
    task = get_task("pricing_engine")
    function_spec = task.get_function("subtotal")
    assert function_spec is not None

    result = run_candidate_tests(
        task,
        function_spec,
        """
def subtotal(order):
    return sum(item["unitPrice"] * item["quantity"] for item in order["items"])
""".strip(),
    )

    assert result.passed
    assert result.tests_passed == 10
    assert result.tests_total == 10
    assert result.case_results is not None
    assert len(result.case_results) == 10
    assert "10/10" in result.feedback


def test_run_tests_reports_failures() -> None:
    task = get_task("pricing_engine")
    function_spec = task.get_function("subtotal")
    assert function_spec is not None

    result = run_candidate_tests(
        task,
        function_spec,
        """
def subtotal(order):
    raise RuntimeError("boom")
""".strip(),
    )

    assert not result.passed
    assert result.tests_passed == 0
    assert result.tests_total == 10
    assert "run_tests failed" in result.feedback or "0/10" in result.feedback


def test_clamp_open_unit_keeps_scores_in_open_interval() -> None:
    assert clamp_open_unit(0.0) == 0.01
    assert clamp_open_unit(1.0) == 0.99
    assert clamp_open_unit(0.42) == 0.42
