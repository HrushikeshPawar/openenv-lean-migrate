"""Smoke tests for the LeanMigrate environment."""

from __future__ import annotations

from lean_migrate.env.models import (
    AnalyzeDepsAction,
    InspectAction,
    RunTestsAction,
    SubmitAction,
)
from lean_migrate.env.target_snippets import TASK_TARGET_SNIPPETS
from lean_migrate.env.state import EpisodeState
from lean_migrate.env.submission_parsers import build_submission_provenance
from lean_migrate.env.tasks import get_task
from lean_migrate.env.verification_ir import build_verification_ir
from lean_migrate.server.lean_migrate_environment import LeanMigrateEnvironment


def test_reset_rbac() -> None:
    env = LeanMigrateEnvironment()
    obs = env.reset(task_id="rbac_auth")

    task = get_task("rbac_auth")
    assert obs.task_id == "rbac_auth"
    assert obs.episode_step == 0
    assert obs.progress == 0.0
    assert obs.source_files == task.function_names
    assert len(obs.remaining) == 3
    assert obs.reward is None
    assert obs.reward_details is None


def test_inspect_action() -> None:
    task = get_task("rbac_auth")
    state = EpisodeState.from_task(task)
    action = InspectAction(type="inspect", function_name="findRole")

    observation, reward, done, info = state.apply(action)

    assert reward.score == 0.05
    assert "Description:" in reward.feedback
    assert "Source (python):" in reward.feedback
    assert "Lean spec:" in reward.feedback
    assert "def find_role" in reward.feedback
    assert not done
    assert info["step"] == 1
    assert observation.last_action_type == "inspect"
    assert observation.reward == 0.05
    assert observation.reward_details is not None


def test_analyze_deps_action() -> None:
    task = get_task("rbac_auth")
    state = EpisodeState.from_task(task)
    action = AnalyzeDepsAction(type="analyze_deps", function_name="canAccess")

    _, reward, done, _ = state.apply(action)

    assert reward.score == 0.05
    assert "Dependency graph:" in reward.feedback
    assert "Migration plan:" in reward.feedback
    assert not done


def test_submit_dep_not_met() -> None:
    task = get_task("rbac_auth")
    state = EpisodeState.from_task(task)
    action = SubmitAction(
        type="submit",
        function_name="canAccess",
        target_code="function canAccess() { return true; }",
    )

    _, reward, done, _ = state.apply(action)

    assert reward.score == -0.05
    assert "Unmet dependencies" in reward.feedback
    assert not done


def test_run_tests_passes_python_candidate() -> None:
    task = get_task("pricing_engine")
    state = EpisodeState.from_task(task)
    action = RunTestsAction(
        type="run_tests",
        function_name="subtotal",
        candidate_code="""
def subtotal(order):
    return sum(item["unitPrice"] * item["quantity"] for item in order["items"])
""".strip(),
    )

    _, reward, _, _ = state.apply(action)

    assert reward.score == 0.10
    assert reward.tests_passed == 10
    assert reward.tests_total == 10
    assert "10/10" in reward.feedback
    assert reward.breakdown["property"] == 0.99


def test_run_tests_scores_property_checks_for_failures() -> None:
    task = get_task("pricing_engine")
    state = EpisodeState.from_task(task)
    action = RunTestsAction(
        type="run_tests",
        function_name="subtotal",
        candidate_code="""
def subtotal(order):
    raise RuntimeError("boom")
""".strip(),
    )

    _, reward, _, _ = state.apply(action)

    assert reward.score == -0.1
    assert reward.tests_passed == 0
    assert reward.tests_total == 10
    assert reward.breakdown["property"] == 0.01


def test_inspect_formats_verified_rust_dependencies(monkeypatch) -> None:
    import lean_migrate.env.state as state_module

    task = get_task("expression_eval")
    state = EpisodeState.from_task(task)
    state.verified_snippets["evalBinOp"] = (
        "pub fn eval_bin_op(op: Op, a: i64, b: i64) -> Option<i64> { match op { "
        "Op::Add => Some(a + b), Op::Sub => Some(a - b), Op::Mul => Some(a * b), "
        "Op::Div => if b == 0 { None } else { Some(a / b) } } }"
    )

    monkeypatch.setattr(
        state_module,
        "_format_rust_snippet",
        lambda snippet: "FORMATTED_SNIPPET",
    )

    action = InspectAction(type="inspect", function_name="evalExpr")
    _, reward, _, _ = state.apply(action)

    assert reward.score == 0.05
    assert "FORMATTED_SNIPPET" in reward.feedback


def test_submit_accepts_sample_checked_code() -> None:
    task = get_task("rbac_auth")
    state = EpisodeState.from_task(task)
    action = SubmitAction(
        type="submit",
        function_name="findRole",
        target_code=TASK_TARGET_SNIPPETS["rbac_auth"]["findRole"],
    )

    observation, reward, done, _ = state.apply(action)

    assert abs(reward.score - (1 / 3)) < 1e-9
    assert reward.tests_passed == 10
    assert reward.tests_total == 10
    assert "VERIFIED" in reward.feedback
    assert "IR built for 'findRole'" in reward.feedback
    assert "findRole" in observation.verified
    assert not done


def test_submit_accepts_typescript_return_annotation() -> None:
    task = get_task("rbac_auth")
    function_spec = task.get_function("findRole")
    assert function_spec is not None

    result = build_verification_ir(
        task,
        function_spec,
        """
export function findRole(roles: Role[], name: string): Role | null {
  return roles.find((role) => role.name === name) ?? null;
}
""".strip(),
    )

    assert result.ready
    assert result.provenance is not None
    assert result.provenance.parse_ok
    assert result.provenance.parser.startswith("tree-sitter.")
    assert result.lean_code is not None


def test_tree_sitter_parser_handles_async_typescript() -> None:
    task = get_task("rbac_auth")
    function_spec = task.get_function("findRole")
    assert function_spec is not None

    provenance = build_submission_provenance(
        task,
        function_spec,
        """
export async function findRole(roles: Role[], name: string): Role | null {
  return roles.find((role) => role.name === name) ?? null;
}
""".strip(),
    )

    assert provenance.parse_ok
    assert provenance.parser.startswith("tree-sitter.")


def test_submit_rejects_wrong_code() -> None:
    task = get_task("pricing_engine")
    state = EpisodeState.from_task(task)
    action = SubmitAction(
        type="submit",
        function_name="subtotal",
        target_code="""
def subtotal(order):
    return 0
""".strip(),
    )

    _, reward, _, _ = state.apply(action)

    assert reward.score == -0.05
    assert reward.tests_passed is not None
    assert 0 < reward.tests_passed < reward.tests_total
    assert reward.tests_total == 10
    assert "IR built for 'subtotal'" in reward.feedback
    assert "REJECTED" in reward.feedback


def test_verification_ir_builds_summary() -> None:
    task = get_task("rbac_auth")
    function_spec = task.get_function("findRole")
    assert function_spec is not None

    result = build_verification_ir(
        task,
        function_spec,
        TASK_TARGET_SNIPPETS["rbac_auth"]["findRole"],
    )

    assert result.ready
    assert result.provenance is not None
    assert result.provenance.parse_ok
    assert result.lean_code is not None
    assert "namespace Candidate" in result.lean_code
    assert "def findRole" in result.lean_code
    assert "example : Candidate.findRole" in result.lean_code


def test_submit_accepts_rbac_dependency_bundle() -> None:
    task = get_task("rbac_auth")
    state = EpisodeState.from_task(task)
    target_snippets = TASK_TARGET_SNIPPETS["rbac_auth"]

    for function_name in ["findRole", "hasDirectPermission"]:
        action = SubmitAction(
            type="submit",
            function_name=function_name,
            target_code=target_snippets[function_name],
        )
        _, reward, done, _ = state.apply(action)
        assert reward.score > 0.0
        assert not done

    # Pass only the bare snippet — state auto-bundles verified deps
    action = SubmitAction(
        type="submit",
        function_name="canAccess",
        target_code=target_snippets["canAccess"],
    )

    observation, reward, done, _ = state.apply(action)

    assert reward.score > 0.0
    assert reward.feedback.startswith("VERIFIED")
    assert observation.progress == 1.0
    assert done


def test_verification_ir_reports_sample_mismatches() -> None:
    task = get_task("pricing_engine")
    function_spec = task.get_function("subtotal")
    assert function_spec is not None

    result = build_verification_ir(
        task,
        function_spec,
        """
def subtotal(order):
    return 0
""".strip(),
    )

    assert not result.ready
    assert result.feedback.startswith("IR built for 'subtotal':")
    assert "sample mismatches:" in result.feedback
    assert "expected=" in result.feedback


def test_topo_order_no_cycles() -> None:
    for task_id in ["rbac_auth", "pricing_engine", "payment_saga"]:
        task = get_task(task_id)
        order = task.topo_order
        assert len(order) == len(set(order))
        assert len(order) == len(task.functions)


def test_all_tasks_load() -> None:
    for task_id in ["rbac_auth", "pricing_engine", "payment_saga"]:
        task = get_task(task_id)
        assert len(task.functions) > 0
        assert task.lean_spec_full()


def test_progress_tracking() -> None:
    task = get_task("rbac_auth")
    state = EpisodeState.from_task(task)
    assert state.progress == 0.0
    state.verified.add("findRole")
    assert abs(state.progress - 1 / 3) < 0.01
