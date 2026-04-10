---
title: LeanMigrate OpenEnv Environment
emoji: 🧠
colorFrom: green
colorTo: pink
sdk: docker
pinned: false
app_port: 8000
base_path: /web
tags:
  - openenv
---

LeanMigrate is a code-migration environment where an agent migrates real business logic one function at a time. Lean 4 is the verifier, and the live environment now builds an internal verification IR from the submitted target code using Python `ast` for Python and tree-sitter for TypeScript before Lean checks it against the formal specification.

## Tasks

| Task             | Migration                                 | Difficulty | Max Steps |
| ---------------- | ----------------------------------------- | ---------- | --------- |
| `rbac_auth`      | Python -> TypeScript                      | Easy       | 15        |
| `pricing_engine` | JavaScript -> Python                      | Medium     | 25        |
| `payment_saga`   | Express.js -> Python/FastAPI + Lean proof | Hard       | 40        |

## Environment

The environment exposes the standard OpenEnv-style server and client interfaces.

### Task Selection

The repo ships three tasks, and the environment runs one task per episode.

Choose the task in one of two ways:

* Set `TASK_ID` before launching the environment or running inference.
* Pass `task_id` when resetting the environment if your client supports per-episode resets.

Valid task IDs are `rbac_auth`, `pricing_engine`, and `payment_saga`.

### Actions

`LeanMigrateAction` is a typed Pydantic action model with four variants:

* `inspect` returns the source fragment for one function.
* `analyze_deps` returns the dependency graph and submission order.
* `run_tests` executes `candidate_code` against task sample cases.
* `submit` sends `target_code` through the internal verification IR, which builds a Lean mirror of the submitted behavior and verifies it with Lean.

The two code fields have different roles:

* `candidate_code` is the working implementation you want to test locally before submission.
* `target_code` is the final implementation you submit for verification.
* `lean_proof` is only required for proof tasks, currently `payment_saga`'s `no_double_charge_proof`.

### Observation

`LeanMigrateObservation` contains episode metadata, task metadata, verification progress, and the feedback from the previous step.

It also includes an embedded `reward_details` object so the environment can expose both the scalar OpenEnv reward and the richer grading breakdown.

### Rewards

Rewards are shaped to reflect partial progress:

* `inspect` and `analyze_deps` return small shaping rewards.
* `run_tests` provides a lightweight signal from sample-case execution.
* `submit` gives positive reward when Lean accepts the candidate and a small penalty on rejection.
* Exported scores are clamped below `1.0` for validator compatibility.

`payment_saga` also supports a proof-only submission for the `no_double_charge` theorem.

## Setup

```bash
uv sync
cd lean && lake build
uv run pytest -q
```

Run the deterministic baseline:

```bash
uv run python baseline/run_baseline.py
```

Run the structured inference script:

```bash
API_BASE_URL=https://router.huggingface.co/v1 \
MODEL_NAME=Qwen/Qwen2.5-72B-Instruct \
HF_TOKEN=... \
TASK_ID=rbac_auth \
uv run python inference.py
```

`inference.py` uses the OpenAI client against the Hugging Face router with `Qwen/Qwen2.5-72B-Instruct`. It reads credentials from `HF_TOKEN` and emits structured stdout logs in the required `[START]`, `[STEP]`, `[END]` format. The TypeScript submission path is parsed with tree-sitter, which keeps the verifier extensible for future languages like C++ and Rust.

## Baseline

The deterministic baseline uses the canonical Lean fragments shipped with the task registry.

| Task             | Score   |
| ---------------- | ------- |
| `rbac_auth`      | `0.990` |
| `pricing_engine` | `0.990` |
| `payment_saga`   | `0.990` |
| `overall`        | `0.990` |

## Full Playthrough

Run the step-by-step replay for all three tasks:

```bash
uv run python scripts/play_all_tasks.py
```

This walks through `inspect`, `analyze_deps`, `run_tests`, and `submit` in dependency order and uses the real task code bundled with the repo.

Export the Lean business-logic mirror for one task function:

```bash
uv run python scripts/export_lean_business_logic.py \
  --task-id pricing_engine \
  --function-name finalPrice \
  --source-file tasks/pricing/source.js
```

The exporter reads a submitted source file, runs the same IR pipeline used by verification, and prints the commented Lean mirror for the selected function. Use `--include-proof` if you want to export a proof-only Lean fragment from `payment_saga`.

## Docker Build

```bash
uv run openenv build
docker run --rm -p 8000:8000 openenv-lean_migrate:latest
```

The Docker image builds the Lean 4 artifacts with `lake build`, installs the Python package with `uv sync`, and includes `nodejs` + `tsx` so TypeScript task tests can run in the same container.

### RBAC TypeScript Testing

`run_tests` looks for `tsx`, `ts-node`, or `node` on the machine running the grader. This only applies to `rbac_auth`, which is the only task that targets TypeScript today. The other two tasks, `pricing_engine` and `payment_saga`, still run through the Python grader path.

If you are testing `rbac_auth` on your host machine, install a Node runtime first:

```bash
npm install -g tsx
uv run pytest tests/test_env_grader.py -q
```

Or run the tests inside the Docker image, which now includes the runtime:

```bash
uv run openenv build
docker run --rm openenv-lean_migrate:latest uv run pytest tests/test_env_grader.py -q
```

## OpenEnv Push

The environment is configured for `openenv push` from the `lean_migrate/` directory:

```bash
openenv push
```

OpenEnv uses `lean_migrate.server.app` as the FastAPI entry point and `lean_migrate.server.lean_migrate_environment` as the environment implementation.

## Project Layout

* `lean/` contains the Lean 4 specifications.
* `env/` contains the task registry, state machine, and grader.
* `lean_backend/` contains Lean verification backends.
* `tasks/` contains the source bundles shown to the agent.
* `baseline/` contains the deterministic baseline runner.
* `tests/` contains smoke tests and the Lean backend benchmark.
