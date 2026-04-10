"""Autonomous inference runner for LeanMigrate (v2)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any, Literal, Optional

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lean_migrate.env.grader import clamp_open_unit, oracle_result
from lean_migrate.env.models import (
    AnalyzeDepsAction,
    InspectAction,
    LeanMigrateAction,
    LeanMigrateObservation,
    RunTestsAction,
    SubmitAction,
)
from lean_migrate.env.tasks import FunctionSpec, Task, get_task, list_tasks
from lean_migrate.server.lean_migrate_environment import LeanMigrateEnvironment

load_dotenv()  # Load environment variables from .env file

API_BASE_URL = os.getenv(
    "API_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
)
MODEL_NAME = os.getenv("MODEL_NAME", "gemini-3.1-flash-lite-preview")
# Prefer the documented Hugging Face token, but keep the Gemini env var as a
# fallback for older local setups.
# API_KEY = os.getenv("HF_TOKEN")
API_KEY = os.getenv("HF_TOKEN") or os.getenv("GEMINI_API_KEY")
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
        f"[STEP] step={step} action={action_str} reward={clamp_open_unit(reward):.2f} done={str(done).lower()} feedback={feedback_value}",
        flush=True,
    )


def log_end(success: bool, steps: int, score: float, rewards: list[float]) -> None:
    rewards_value = ",".join(
        f"{clamp_open_unit(reward):.2f}" for reward in rewards
    )
    print(
        f"[END] success={str(success).lower()} steps={steps} score={clamp_open_unit(score):.2f} rewards={rewards_value}",
        flush=True,
    )


class ActionRequest(BaseModel):
    """Structured output schema for LLM action responses.

    For submit: do NOT include target_code — the system automatically uses the
    last candidate_code you provided via run_tests. Only include lean_proof for
    proof tasks (payment_saga).
    """

    type: Literal["inspect", "analyze_deps", "run_tests", "submit"]
    function_name: str = Field(description="Name of the function this action targets.")
    candidate_code: str | None = Field(
        default=None,
        description="Full implementation for run_tests. Omit for other action types.",
    )
    lean_proof: str | None = Field(
        default=None,
        description="Lean proof text. Only required for proof tasks (payment_saga).",
    )


def _get_simple_sample(task: Task, fn: FunctionSpec) -> str:
    cases = task.sample_inputs.get(fn.name, [])
    if not cases or fn.is_proof_required:
        return ""
    case = cases[0]
    expected = oracle_result(task.task_id, fn.name, case.args)
    args_repr = ", ".join(repr(a) for a in case.args)
    if len(args_repr) > 300:
        args_repr = args_repr[:297] + "..."
    return f"Sample: ({args_repr}) → {expected!r}"


def _get_language_notes(task: Task) -> str:
    if task.target_language == "typescript":
        return textwrap.dedent("""
            ## TypeScript notes
            - tsx is available: use TypeScript syntax for parameter types and interfaces.
            - Use top-level `function` declarations — the verifier extracts function declarations with tree-sitter.
              ✓ `function findRole(roles: Role[], name: string): Role | null { ... }`
              ✗ `const findRole = (roles: Role[], name: string) => { ... }`
            - Return type annotations and `export` are allowed; tree-sitter handles them safely.
            - Keep the submission focused on the current function — verified dependencies are auto-injected.
        """).strip()
    return ""


def _get_proof_notes(task: Task) -> str:
    if any(fn.is_proof_required for fn in task.functions):
        return textwrap.dedent("""
            ## Proof task notes
            - Never use `sorry` — the verifier rejects it immediately without Lean compilation.
            - Call `inspect` on the proof function first to read the exact theorem statement.
            - Use qualified ADT constructors from the spec (e.g. `SagaEvent.Reserve`,
              `SagaState.Settled`), not raw strings like `"Reserve"` or `"Settled"`.
        """).strip()
    return ""


def _get_system_prompt(task_id: str) -> str:
    task = get_task(task_id)
    fn_sections = []
    for fn in task.functions:
        sample = _get_simple_sample(task, fn)
        fn_sections.append(
            f"### {fn.name}\n"
            f"Description: {fn.description}\n"
            f"Depends on: {fn.depends_on or ['(none)']}\n"
            f"Source ({task.source_language}):\n```\n{fn.source_fragment}\n```\n"
            + (f"{sample}\n" if sample else "")
        )

    language_notes = _get_language_notes(task)
    proof_notes = _get_proof_notes(task)
    extra_sections = "\n\n".join(s for s in [language_notes, proof_notes] if s)

    return textwrap.dedent(
        f"""
        You are an expert software engineer migrating {task.source_language} code to {task.target_language} with Lean verification.
        Task: {task.display_name}

        ## Recommended workflow
        1. For each function in dependency order: implement → `run_tests` until all cases pass → `submit`.
        2. Dependencies are submitted and verified before their dependents (the system enforces this).
        3. When you `submit`, the system automatically uses the last `candidate_code` you provided
           via `run_tests` — you do NOT re-send the code.
        4. Dependency code is injected automatically when running tests or submitting — write only
           the current function's implementation, not its dependencies.

        ## Available actions (return ONLY a JSON object)
        - inspect: get description + source + Lean spec for a function
          {{"type": "inspect", "function_name": "foo"}}
        - analyze_deps: get dependency graph and migration order for a function
          {{"type": "analyze_deps", "function_name": "foo"}}
        - run_tests: test your implementation (write only this function, not its dependencies)
          {{"type": "run_tests", "function_name": "foo", "candidate_code": "def foo(): ..."}}
        - submit: submit for Lean verification using the last tested code (no code field needed)
          {{"type": "submit", "function_name": "foo"}}
          For proof tasks only: {{"type": "submit", "function_name": "foo", "lean_proof": "..."}}

        {extra_sections}

        ## Functions to migrate
        {"".join(fn_sections)}
        """
    ).strip()


def _model_action(
    client: OpenAI,
    task_id: str,
    observation: LeanMigrateObservation,
    history: list[dict],
) -> dict[str, Any]:
    task = get_task(task_id)
    history_str = "".join(
        f"Step {h['step']}: Action={h['action']}, Reward={h['reward']:.2f}, Feedback={h['feedback']}\n"
        for h in history[-5:]
    )

    fn_context = ""
    if observation.remaining:
        fn = task.get_function(observation.remaining[0])
        if fn:
            fn_context = (
                f"\nCurrent target: {fn.name}\n"
                f"Description: {fn.description}\n"
                f"Source:\n```\n{fn.source_fragment}\n```\n"
            )

    prompt = textwrap.dedent(
        f"""
        Current State:
        - Progress: {observation.progress:.2f}
        - Verified: {", ".join(observation.verified) if observation.verified else "None"}
        - Remaining: {", ".join(observation.remaining)}
        - Failing: {json.dumps(observation.failing)}
        {fn_context}
        Recent History:
        {history_str or "None"}

        Decide the next action. Return ONLY the JSON.
        """
    ).strip()

    try:
        response = client.beta.chat.completions.parse(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": _get_system_prompt(task_id)},
                {"role": "user", "content": prompt},
            ],
            temperature=TEMPERATURE,
            response_format=ActionRequest,
        )
        parsed = response.choices[0].message.parsed
        if parsed is None:
            raise ValueError("No structured output returned")
        return parsed.model_dump()
    except Exception as e:
        print(f"Error calling LLM: {e}")
        return {
            "type": "run_tests",
            "function_name": observation.remaining[0] if observation.remaining else "",
            "candidate_code": "# error",
        }


def _parse_action(action_dict: dict[str, Any]) -> LeanMigrateAction:
    action_type = action_dict.get("type", "run_tests")
    function_name = action_dict.get("function_name", "")
    if action_type == "inspect":
        return InspectAction(type="inspect", function_name=function_name)
    elif action_type == "analyze_deps":
        return AnalyzeDepsAction(type="analyze_deps", function_name=function_name)
    elif action_type == "run_tests":
        return RunTestsAction(
            type="run_tests",
            function_name=function_name,
            candidate_code=action_dict.get("candidate_code", ""),
        )
    elif action_type == "submit":
        return SubmitAction(
            type="submit",
            function_name=function_name,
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
    code_cache: dict[
        str, str
    ] = {}  # function_name -> last candidate_code from run_tests

    try:
        for step in range(1, MAX_STEPS + 1):
            if observation.done:
                break

            action_dict = _model_action(client, task_id, observation, history)

            # Maintain code cache: record tested code, inject it on submit
            fn_name = action_dict.get("function_name", "")
            if action_dict.get("type") == "run_tests":
                code_cache[fn_name] = action_dict.get("candidate_code", "")
            elif action_dict.get("type") == "submit" and fn_name in code_cache:
                action_dict["target_code"] = code_cache[fn_name]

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
        raise RuntimeError(
            "Set HF_TOKEN (or GEMINI_API_KEY) before running inference.py"
        )

    client = OpenAI(base_url=API_BASE_URL, api_key=API_KEY)
    task_ids = [TASK_ID] if TASK_ID else [task["task_id"] for task in list_tasks()]

    for task_id in task_ids:
        await _run_task(client, task_id)


if __name__ == "__main__":
    asyncio.run(main())
