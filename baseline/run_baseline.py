from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lean_migrate.env.models import SubmitAction
from lean_migrate.env.grader import clamp_open_unit
from lean_migrate.env.target_snippets import (
    TASK_TARGET_SNIPPETS,
    build_submission_bundle,
)
from lean_migrate.env.tasks import get_task
from lean_migrate.server.lean_migrate_environment import LeanMigrateEnvironment


def _action_label(function_name: str, is_proof_required: bool) -> str:
    return (
        f"submit_proof({function_name})"
        if is_proof_required
        else f"submit({function_name})"
    )


def submit_task(task_id: str, verbose: bool = True) -> float:
    task = get_task(task_id)
    env = LeanMigrateEnvironment()
    observation = env.reset(task_id=task_id)

    if verbose:
        print(f"\n{'=' * 60}")
        print(f"Task: {task.display_name} ({task_id})")
        print(f"Episode: {observation.episode_id}")
        print(f"Source targets: {', '.join(observation.source_files)}")

    score = 0.0
    verified_target_snippets: dict[str, str] = {}
    target_snippets = TASK_TARGET_SNIPPETS[task_id]
    for function_name in task.topo_order:
        function_spec = task.get_function(function_name)
        if function_spec is None:
            continue

        if verbose:
            print(f"- submitting {function_name}")

        if function_spec.is_proof_required:
            action = SubmitAction(
                type="submit",
                function_name=function_name,
                lean_proof=function_spec.lean_fragment,
            )
        else:
            action = SubmitAction(
                type="submit",
                function_name=function_name,
                target_code=build_submission_bundle(
                    task,
                    function_name,
                    verified_target_snippets,
                    target_snippets[function_name],
                ),
            )

        observation = env.step(action)
        reward_details = observation.reward_details
        score = clamp_open_unit(float(observation.progress))

        if verbose:
            print(f"  reward={clamp_open_unit(float(observation.reward or 0.0)):.3f}")
            if reward_details is not None:
                print(f"  feedback={reward_details.feedback.splitlines()[0]}")
            print(f"  progress={score:.3f}")

        if observation.done:
            break

        if not function_spec.is_proof_required:
            verified_target_snippets[function_name] = target_snippets[function_name]

    return clamp_open_unit(score)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Deterministic LeanMigrate baseline driver"
    )
    parser.add_argument(
        "--tasks",
        nargs="+",
        default=["rbac_auth", "pricing_engine", "payment_saga"],
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    scores: dict[str, float] = {}
    for task_id in args.tasks:
        scores[task_id] = submit_task(task_id, verbose=not args.quiet)

    print(f"\n{'=' * 60}")
    print("Baseline results")
    print(f"{'=' * 60}")
    overall = sum(scores.values()) / len(scores) if scores else 0.0
    for task_id, score in scores.items():
        print(f"{task_id:<20} {score:.3f}")
    print(f"{'-' * 60}")
    print(f"{'overall':<20} {overall:.3f}")


if __name__ == "__main__":
    main()
