from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from openenv.core.env_server.types import State

from .grader import (
    clamp_open_unit,
    build_breakdown,
    run_candidate_tests,
    score_progress,
    score_step_reward,
)
from .models import (
    AnalyzeDepsAction,
    InspectAction,
    LeanMigrateAction,
    LeanMigrateObservation,
    LeanMigrateReward,
    RunTestsAction,
    SubmitAction,
)
from .target_snippets import dependency_closure
from .tasks import Task
from .verification_ir import build_verification_ir
from ..lean_backend.interface import LeanBackend
from ..lean_backend.kimina_backend import get_backend


INSPECT_REWARD = 0.05
ANALYZE_DEPS_REWARD = 0.05
RUN_TESTS_SUCCESS_REWARD = 0.10


@dataclass
class EpisodeState:
    episode_id: str
    task: Task
    backend: LeanBackend
    step_count: int = 0
    verified: set[str] = field(default_factory=set)
    failing: dict[str, str] = field(default_factory=dict)
    last_feedback: str | None = None
    last_action_type: str | None = None
    last_step_reward: float | None = None
    last_tests_passed: int | None = None
    last_tests_total: int | None = None
    last_reward_details: LeanMigrateReward | None = None
    cumulative_score: float = 0.0
    verified_snippets: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_task(
        cls,
        task: Task,
        backend: LeanBackend | None = None,
        episode_id: str | None = None,
    ) -> "EpisodeState":
        return cls(
            episode_id=episode_id or str(uuid.uuid4()),
            task=task,
            backend=backend or get_backend(),
        )

    @property
    def remaining(self) -> list[str]:
        return [
            function_name
            for function_name in self.task.function_names
            if function_name not in self.verified
        ]

    @property
    def ready_to_submit(self) -> list[str]:
        ready_functions: list[str] = []
        for function_name in self.remaining:
            dependencies = self.task.dependency_graph.get(function_name, [])
            if all(dependency in self.verified for dependency in dependencies):
                ready_functions.append(function_name)
        return ready_functions

    @property
    def progress(self) -> float:
        return score_progress(len(self.verified), len(self.task.functions))

    @property
    def suggested_function(self) -> str | None:
        ready_functions = self.ready_to_submit
        return ready_functions[0] if ready_functions else None

    def to_observation(self) -> LeanMigrateObservation:
        return LeanMigrateObservation(
            episode_id=self.episode_id,
            task_id=self.task.task_id,
            episode_step=self.step_count,
            max_steps=self.task.max_steps,
            source_language=self.task.source_language,
            target_language=self.task.target_language,
            source_files=self.task.source_files,
            verified=sorted(self.verified),
            failing=dict(self.failing),
            remaining=self.remaining,
            progress=self.progress,
            last_action_type=self.last_action_type,
            last_action_feedback=self.last_feedback,
            last_step_reward=self.last_step_reward,
            done=False,
            reward=self.last_step_reward,
            reward_details=self.last_reward_details,
        )

    def apply(
        self, action: LeanMigrateAction
    ) -> tuple[LeanMigrateObservation, LeanMigrateReward, bool, dict[str, object]]:
        self.step_count += 1
        self.last_action_type = action.type
        self.last_tests_passed = None
        self.last_tests_total = None

        if action.type == "inspect":
            reward_value, feedback, proof_compiled, breakdown = self._handle_inspect(
                action
            )
        elif action.type == "analyze_deps":
            reward_value, feedback, proof_compiled, breakdown = (
                self._handle_analyze_deps(action)
            )
        elif action.type == "run_tests":
            reward_value, feedback, proof_compiled, breakdown = self._handle_run_tests(
                action
            )
        elif action.type == "submit":
            reward_value, feedback, proof_compiled, breakdown = self._handle_submit(
                action
            )
        else:
            reward_value, feedback, proof_compiled, breakdown = (
                clamp_open_unit(0.0),
                "Unknown action type.",
                None,
                build_breakdown(clamp_open_unit(0.0)),
            )

        self.last_feedback = feedback
        self.last_step_reward = reward_value
        self.cumulative_score = clamp_open_unit(self.progress)
        done = self.progress >= 1.0 or self.step_count >= self.task.max_steps

        function_name = getattr(action, "function_name", "")
        lean_error = (
            self.failing.get(function_name) if function_name in self.failing else None
        )

        reward = LeanMigrateReward(
            score=reward_value,
            cumulative_score=self.cumulative_score,
            tests_passed=self.last_tests_passed,
            tests_total=self.last_tests_total,
            proof_compiled=proof_compiled,
            breakdown=breakdown,
            feedback=feedback,
            lean_error=lean_error,
        )
        self.last_reward_details = reward

        observation = self.to_observation()
        observation.done = done
        observation.reward = reward_value
        observation.reward_details = reward

        return (
            observation,
            reward,
            done,
            {
                "progress": self.progress,
                "verified": sorted(self.verified),
                "step": self.step_count,
            },
        )

    def _bundle_with_deps(self, function_name: str, snippet: str) -> str:
        """Prepend verified dependency snippets to the given code snippet."""
        parts = [
            self.verified_snippets[dep]
            for dep in dependency_closure(self.task, function_name)
            if dep in self.verified_snippets
        ]
        parts.append(snippet)
        return "\n\n".join(parts).strip()

    def _handle_inspect(
        self, action: InspectAction
    ) -> tuple[float, str, bool | None, dict[str, float]]:
        function_spec = self.task.get_function(action.function_name)
        if function_spec is None:
            return (
                clamp_open_unit(0.0),
                f"Function '{action.function_name}' not found in this task.",
                None,
                build_breakdown(clamp_open_unit(0.0)),
            )

        feedback = (
            f"Function: {function_spec.name}\n"
            f"Description: {function_spec.description}\n"
            f"Depends on: {function_spec.depends_on or ['(none)']}\n"
            f"Proof required: {function_spec.is_proof_required}\n\n"
            f"Source ({self.task.source_language}):\n{function_spec.source_fragment}\n\n"
            f"Lean spec:\n{function_spec.lean_fragment}\n"
        )
        return INSPECT_REWARD, feedback, None, build_breakdown(INSPECT_REWARD)

    def _handle_analyze_deps(
        self, action: AnalyzeDepsAction
    ) -> tuple[float, str, bool | None, dict[str, float]]:
        function_spec = self.task.get_function(action.function_name)
        if function_spec is None:
            return (
                clamp_open_unit(0.0),
                f"Function '{action.function_name}' not found.",
                None,
                build_breakdown(clamp_open_unit(0.0)),
            )

        dependencies = function_spec.depends_on
        graph_lines = [
            f"  - {function_name}: {self.task.dependency_graph.get(function_name, []) or ['(none)']}"
            for function_name in self.task.topo_order
        ]
        plan_lines = [
            f"  {index + 1}. {function_name}"
            for index, function_name in enumerate(self.task.topo_order)
        ]
        dependency_lines = [
            f"  - {dependency}: {'verified' if dependency in self.verified else 'not yet verified'}"
            for dependency in dependencies
        ] or ["  (none)"]

        feedback = (
            f"Dependencies for '{action.function_name}':\n"
            + "\n".join(dependency_lines)
            + f"\n\nDependency graph:\n"
            + "\n".join(graph_lines)
            + f"\n\nMigration plan:\n"
            + "\n".join(plan_lines)
        )
        return ANALYZE_DEPS_REWARD, feedback, None, build_breakdown(
            ANALYZE_DEPS_REWARD
        )

    def _handle_run_tests(
        self, action: RunTestsAction
    ) -> tuple[float, str, bool | None, dict[str, float]]:
        function_spec = self.task.get_function(action.function_name)
        if function_spec is None:
            return (
                clamp_open_unit(0.0),
                f"Function '{action.function_name}' not found.",
                None,
                build_breakdown(clamp_open_unit(0.0)),
            )

        bundled_code = self._bundle_with_deps(action.function_name, action.candidate_code)
        result = run_candidate_tests(self.task, function_spec, bundled_code)
        feedback = result.feedback
        self.last_tests_passed = result.tests_passed
        self.last_tests_total = result.tests_total
        reward_value = (
            RUN_TESTS_SUCCESS_REWARD
            if result.passed
            else -0.01 * max(1, result.tests_total - result.tests_passed)
        )
        breakdown = build_breakdown(
            0.0,
            property_score=result.tests_passed / result.tests_total
            if result.tests_total
            else 0.0,
        )
        return reward_value, feedback, None, breakdown

    def _handle_submit(
        self, action: SubmitAction
    ) -> tuple[float, str, bool | None, dict[str, float]]:
        function_spec = self.task.get_function(action.function_name)
        if function_spec is None:
            return (
                -0.05,
                f"Function '{action.function_name}' not found. No score awarded.",
                None,
                build_breakdown(0.0),
            )

        unmet_dependencies = [
            dependency
            for dependency in function_spec.depends_on
            if dependency not in self.verified
        ]
        if unmet_dependencies:
            feedback = (
                f"Cannot submit '{action.function_name}' yet.\n"
                f"Unmet dependencies: {unmet_dependencies}\n"
                f"Verify these first: {unmet_dependencies}"
            )
            return -0.05, feedback, None, build_breakdown(0.0)

        ir_result = None
        if not function_spec.is_proof_required:
            target_code = action.target_code
            if not target_code:
                return (
                    -0.05,
                    f"'{action.function_name}' has no code to submit. Run `run_tests` first so the system can record your implementation.",
                    None,
                    build_breakdown(0.0),
                )

            bundled_target = self._bundle_with_deps(action.function_name, target_code)
            ir_result = build_verification_ir(self.task, function_spec, bundled_target)
            if not ir_result.ready or ir_result.lean_code is None:
                if ir_result.run_result is not None:
                    self.last_tests_passed = ir_result.run_result.tests_passed
                    self.last_tests_total = ir_result.run_result.tests_total
                property_score = 0.0
                if (
                    ir_result.run_result is not None
                    and ir_result.run_result.tests_total
                ):
                    property_score = (
                        ir_result.run_result.tests_passed
                        / ir_result.run_result.tests_total
                    )
                return (
                    -0.05,
                    (
                        f"REJECTED: '{action.function_name}' failed IR validation.\n"
                        f"{ir_result.feedback}"
                    ),
                    False,
                    build_breakdown(0.0, property_score=property_score),
                )

        if function_spec.is_proof_required:
            if not action.lean_proof:
                return (
                    -0.05,
                    (
                        f"'{action.function_name}' requires a Lean proof. Provide lean_proof before submitting."
                    ),
                    False,
                    build_breakdown(0.0, proof=0.0),
                )

            result = self.backend.verify_proof(
                spec_module=self.task.lean_spec_module,
                proof_code=action.lean_proof,
            )
            proof_compiled = result.passed
            self.last_tests_passed = None
            self.last_tests_total = None
        else:
            result = self.backend.verify(
                spec_module=self.task.lean_spec_module,
                function_name=action.function_name,
                code=ir_result.lean_code
                if ir_result is not None
                else action.target_code,
                symbol_name=(
                    f"Candidate.{action.function_name}"
                    if ir_result is not None and ir_result.lean_code is not None
                    else None
                ),
                sample_checks=[],
            )
            proof_compiled = None
            self.last_tests_total = (
                ir_result.run_result.tests_total
                if ir_result and ir_result.run_result
                else None
            )
            self.last_tests_passed = (
                self.last_tests_total
                if result.passed and self.last_tests_total
                else 0
                if self.last_tests_total
                else None
            )

        if result.passed:
            self.verified.add(action.function_name)
            self.failing.pop(action.function_name, None)
            if not function_spec.is_proof_required and action.target_code:
                self.verified_snippets[action.function_name] = action.target_code
            reward_value = score_step_reward(True, len(self.task.functions))
            if function_spec.is_proof_required:
                breakdown = build_breakdown(1.0, proof=1.0)
                feedback = (
                    f"VERIFIED: '{action.function_name}' accepted by LEAN.\n"
                    f"Latency: {result.latency_ms}ms\n"
                    f"Progress: {len(self.verified)}/{len(self.task.functions)} functions verified."
                )
            else:
                breakdown = build_breakdown(
                    1.0,
                    property_score=1.0 if self.last_tests_total else 0.0,
                )
                feedback = (
                    f"VERIFIED: '{action.function_name}' accepted by IR + LEAN.\n"
                    f"{ir_result.feedback if ir_result is not None else ''}\n"
                    f"Latency: {result.latency_ms}ms\n"
                    f"Progress: {len(self.verified)}/{len(self.task.functions)} functions verified."
                )
        else:
            self.failing[action.function_name] = result.error
            reward_value = score_step_reward(False, len(self.task.functions))
            breakdown = build_breakdown(0.0)
            if function_spec.is_proof_required:
                feedback = (
                    f"REJECTED: '{action.function_name}' failed LEAN verification.\n"
                    f"Latency: {result.latency_ms}ms\n\n"
                    f"LEAN error:\n{result.error}\n\n"
                    f"Hint: Check that your code matches the LEAN spec exactly. Use 'inspect {action.function_name}' to review the spec."
                )
            else:
                feedback = (
                    f"REJECTED: '{action.function_name}' failed LEAN verification.\n"
                    f"{ir_result.feedback if ir_result is not None else ''}\n\n"
                    f"Latency: {result.latency_ms}ms\n\n"
                    f"LEAN error:\n{result.error}\n\n"
                    f"Hint: Check that your code matches the generated Lean mirror and the LEAN spec exactly. Use 'inspect {action.function_name}' to review the spec."
                )

        return reward_value, feedback, proof_compiled, breakdown
