"""Autonomous inference runner for LeanMigrate (v2)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lean_migrate.env.models import (
    LeanMigrateAction,
    LeanMigrateObservation,
    RunTestsAction,
    SubmitAction,
)
from lean_migrate.env.tasks import get_task, list_tasks
from lean_migrate.server.lean_migrate_environment import LeanMigrateEnvironment

load_dotenv()  # Load environment variables from .env file

API_BASE_URL = os.getenv("API_BASE_URL", "https://router.huggingface.co/v1")
MODEL_NAME = os.getenv("MODEL_NAME", "Qwen/Qwen2.5-72B-Instruct")
API_KEY = os.getenv("HF_TOKEN")
TASK_ID = os.getenv("TASK_ID")
MAX_STEPS = int(os.getenv("MAX_STEPS", "50"))
TEMPERATURE = float(os.getenv("TEMPERATURE", "0.2"))


def log_start(task: str, env: str, model: str) -> None:
    print(f"[START] task={task} env={env} model={model}", flush=True)


def log_step(
    step: int, action: dict, reward: float, done: bool, feedback: Optional[str]
) -> None:
    action_str = json.dumps(action)
    feedback_value = " ".join(feedback.split()) if feedback else "null"
    print(
        f"[STEP] step={step} action={action_str} reward={reward:.2f} done={str(done).lower()} feedback={feedback_value}",
        flush=True,
    )


def log_end(success: bool, steps: int, score: float, rewards: list[float]) -> None:
    rewards_value = ",".join(f"{reward:.2f}" for reward in rewards)
    print(
        f"[END] success={str(success).lower()} steps={steps} score={score:.2f} rewards={rewards_value}",
        flush=True,
    )


def _get_system_prompt(task_id: str) -> str:
    task = get_task(task_id)
    source_code = ""
    # Attempt to load source code for context
    source_dir = Path(__file__).resolve().parent / "tasks"
    # Note: In a real environment, we'd pull this more robustly

    return textwrap.dedent(
        f"""
        You are an expert software engineer migrating code to a Lean-verified environment.
        Task: {task.display_name}
        Source Language: {task.source_language}
        Target Language: {task.target_language}
        
        Available Actions:
        1. run_tests: Test your implementation. Requires 'function_name' and 'candidate_code'.
        2. submit: Submit final code for verification. Requires 'function_name' and either 'target_code' or 'lean_proof'.

        Goals:
        - Migrate all functions in {task.target_language}.
        - Ensure they satisfy the Lean specification.
        - You must migrate dependencies before their dependents.

        Respond ONLY with a JSON object representing the action.
        Example: {{"type": "run_tests", "function_name": "add", "candidate_code": "def add(a, b): return a + b"}}
        """
    ).strip()


def _model_action(
    client: OpenAI,
    task_id: str,
    observation: LeanMigrateObservation,
    history: list[dict],
) -> dict[str, Any]:
    # Construct history string
    history_str = ""
    for h in history[-5:]:
        history_str += f"Step {h['step']}: Action={h['action']}, Reward={h['reward']:.2f}, Feedback={h['feedback']}\n"

    prompt = textwrap.dedent(
        f"""
        Current State:
        - Progress: {observation.progress:.2f}
        - Verified: {", ".join(observation.verified) if observation.verified else "None"}
        - Remaining: {", ".join(observation.remaining)}
        - Failing: {json.dumps(observation.failing)}

        Recent History:
        {history_str if history_str else "None"}

        Decide the next action. Return ONLY the JSON.
        """
    ).strip()

    try:
        response = client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": _get_system_prompt(task_id)},
                {"role": "user", "content": prompt},
            ],
            temperature=TEMPERATURE,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content or "{}"
        return json.loads(content)
    except Exception as e:
        print(f"Error calling LLM: {e}")
        return {
            "type": "run_tests",
            "function_name": observation.remaining[0],
            "candidate_code": "# error",
        }


def _parse_action(action_dict: dict[str, Any]) -> LeanMigrateAction:
    action_type = action_dict.get("type", "run_tests")
    if action_type == "run_tests":
        return RunTestsAction(
            type="run_tests",
            function_name=action_dict.get("function_name", ""),
            candidate_code=action_dict.get("candidate_code", ""),
        )
    elif action_type == "submit":
        return SubmitAction(
            type="submit",
            function_name=action_dict.get("function_name", ""),
            target_code=action_dict.get("target_code"),
            lean_proof=action_dict.get("lean_proof"),
        )
    # Default fallback
    return RunTestsAction(type="run_tests", function_name="", candidate_code="")


async def _run_task(client: OpenAI, task_id: str) -> None:
    env = LeanMigrateEnvironment()
    observation = env.reset(task_id=task_id)

    log_start(task=task_id, env="lean_migrate", model=MODEL_NAME)

    rewards: list[float] = []
    steps_taken = 0
    success = False
    history: list[dict] = []

    try:
        for step in range(1, MAX_STEPS + 1):
            if observation.done:
                break

            action_dict = _model_action(client, task_id, observation, history)
            action = _parse_action(action_dict)

            observation = env.step(action)
            reward_value = float(observation.reward or 0.0)
            rewards.append(reward_value)
            steps_taken = step

            feedback = observation.last_action_feedback
            if observation.reward_details and observation.reward_details.lean_error:
                feedback = (
                    (feedback or "")
                    + " | Lean Error: "
                    + observation.reward_details.lean_error
                )

            log_step(
                step=step,
                action=action_dict,
                reward=reward_value,
                done=observation.done,
                feedback=feedback,
            )

            history.append(
                {
                    "step": step,
                    "action": action_dict,
                    "reward": reward_value,
                    "feedback": feedback,
                }
            )

            if observation.done:
                break

        success = observation.progress >= 1.0
    finally:
        log_end(
            success=success,
            steps=steps_taken,
            score=float(observation.progress),
            rewards=rewards,
        )


async def main() -> None:
    if not API_KEY:
        raise RuntimeError("Set HF_TOKEN before running inference_v2.py")

    client = OpenAI(base_url=API_BASE_URL, api_key=API_KEY)
    task_ids = [TASK_ID] if TASK_ID else [task["task_id"] for task in list_tasks()]

    for task_id in task_ids:
        await _run_task(client, task_id)


if __name__ == "__main__":
    asyncio.run(main())
