# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install dependencies
uv sync

# Build Lean 4 specifications (required before running tests)
cd lean && lake build

# Run all tests
uv run pytest -q

# Run a single test file
uv run pytest tests/test_env_grader.py -q

# Run deterministic baseline (defaults to the original 3-task baseline)
uv run python baseline/run_baseline.py

# Run deterministic baseline across all 8 tasks
uv run python baseline/run_baseline.py --tasks \
  rbac_auth pricing_engine payment_saga \
  path_canonicalizer expression_eval lru_cache shortest_path interval_scheduler

# Run full step-by-step replay of all eight tasks
uv run python scripts/play_all_tasks.py

# Run inference script (requires env vars)
API_BASE_URL=https://router.huggingface.co/v1 \
MODEL_NAME=Qwen/Qwen2.5-72B-Instruct \
HF_TOKEN=... \
TASK_ID=rbac_auth \
uv run python inference.py
```

When `TASK_ID` is unset, `inference.py` runs all 8 tasks sequentially.

```bash
# Export Lean business-logic mirror for a function
uv run python scripts/export_lean_business_logic.py \
  --task-id pricing_engine \
  --function-name finalPrice \
  --source-file tasks/pricing/source.js

```

```bash
# Build and run Docker image
uv run openenv build
docker run --rm -p 8000:8000 openenv-lean_migrate:latest
```
The Docker image includes Lean 4, the Python environment, `nodejs` + `tsx` for TypeScript tests, and the Rust toolchain for Rust tasks.

# Pre-submission validation
./scripts/validate-submission.sh <hf-space-url>
```

**RBAC TypeScript tests** require a Node runtime:

```bash
npm install -g tsx
uv run pytest tests/test_env_grader.py -q
```

## Architecture

LeanMigrate is an OpenEnv environment where an AI agent migrates real business-logic functions from one language to another and gets those migrations formally verified against Lean 4 specifications.

### Eight Tasks

| Task                  | Migration                    | Difficulty        | Functions | Proof? |
| --------------------- | ---------------------------- | ----------------- | --------- | ------ |
| `rbac_auth`           | Python → TypeScript          | Easy (15 steps)   | 3         | No     |
| `pricing_engine`      | JavaScript → Python          | Medium (25 steps) | 5         | No     |
| `path_canonicalizer`  | C → Rust                     | Medium (25 steps) | 4         | Yes    |
| `expression_eval`     | C → Rust                     | Medium (25 steps) | 3         | Yes    |
| `payment_saga`        | JavaScript → Python          | Hard (40 steps)   | 4         | Yes    |
| `lru_cache`           | C++ → Rust                   | Hard (40 steps)   | 4         | Yes    |
| `shortest_path`       | C++ → Rust                   | Hard (40 steps)   | 3         | Yes    |
| `interval_scheduler`  | C++ → Rust                   | Hard (40 steps)   | 3         | Yes    |

Tasks are defined in `env/tasks.py` as frozen `Task` dataclasses, each containing `FunctionSpec` objects with source fragments, Lean fragments, dependency information, and Rust dispatch/proof flags.

### Verification Pipeline (the critical path)

When an agent submits code, it goes through a two-stage pipeline:

1. **Verification IR** (`env/verification_ir.py`): Parses the submitted code (Python AST, TypeScript tree-sitter, or Rust cargo harness), runs sample cases against an oracle, computes a behavior digest, and generates a Lean mirror file (`namespace Candidate`) that embeds the canonical Lean definitions plus `native_decide`-powered sample checks.

2. **Lean Backend** (`lean_backend/`): The generated Lean code is fed to a backend that compiles it against the formal spec:
   - `StdinBackend` (default): Invokes the local `lean --stdin` binary, requires `cd lean && lake build` first.
   - `KiminaBackend`: HTTP backend at `KIMINA_URL` (default `http://localhost:12332`). Select with `LEAN_BACKEND=kimina`.
    - `AeneasBackend`: Experimental backend that uses Aeneas to extract Lean proofs from Rust code. Select with `LEAN_BACKEND=aeneas`; it is optional and not part of the default grading path.

Backend selection: `lean_backend/kimina_backend.py:get_backend()` reads the `LEAN_BACKEND` env var.

### Action / Observation Loop

`env/state.py:EpisodeState.apply()` is the central dispatch. It handles four action types:

- `inspect` → returns `FunctionSpec.source_fragment` (small shaping reward)
- `analyze_deps` → returns dependency graph and topological order (small shaping reward)
- `run_tests` → runs `candidate_code` against sample cases via subprocess (small negative reward on failure)
- `submit` → runs the full IR + Lean verification pipeline (positive reward on pass, -0.05 on rejection)

Reward for a successful submit: `1.0 / total_function_count`. Exported scores clamp below `1.0` for validator compatibility. Episode ends when all functions are verified or `max_steps` is reached.

### Server and Client

- `server/app.py`: FastAPI app created via `openenv-core`'s `create_app()`, mounted at port 8000.
- `server/lean_migrate_environment.py`: Wraps `EpisodeState` in the OpenEnv `Environment` interface (`reset`, `step`, `state`).
- `client.py`: Thin async client wrapper over `openenv-core`.
- `inference.py`: OpenAI-client-based agent that emits the mandatory `[START]`/`[STEP]`/`[END]` stdout log format required by the hackathon evaluator.

### Key Data Flow for `submit`

```
SubmitAction.target_code
  → build_verification_ir()           # env/verification_ir.py
      → _parse_provenance()           # validates syntax, extracts arity
      → run_candidate_tests()         # env/grader.py — runs via subprocess
      → _render_lean_mirror()         # generates Lean code in Candidate namespace
  → backend.verify()                  # lean_backend/
      → Lean compiler output
  → EpisodeState updates verified/failing sets
```

### Lean Specifications

Located in `lean/`: `AuthSpec.lean`, `PricingSpec.lean`, `SagaSpec.lean`, `PathSpec.lean`, `ExprSpec.lean`, `LruSpec.lean`, `ShortestPathSpec.lean`, and `IntervalSpec.lean`. These define the types and formal theorems for all eight tasks. Proof tasks use `backend.verify_proof()`; `payment_saga` proves `no_double_charge`, while the Rust proof tasks prove their task-specific theorems.

### Oracle vs. Submitted Code

`env/grader.py` contains Python oracle implementations of every task function. These are used to compute expected outputs for test cases and to verify behavior digests in the IR pipeline. The oracle is the ground truth — submission must match it exactly.

### Package Layout

The Python package namespace is `lean_migrate.*` (configured in `pyproject.toml`), mapping source directories:

- `lean_migrate.env` → `env/`
- `lean_migrate.server` → `server/`
- `lean_migrate.lean_backend` → `lean_backend/`
- `lean_migrate` → root (for `client.py`, `models.py`, `inference.py`)

### Environment Variables

| Variable                              | Purpose                           | Default                  |
| ------------------------------------- | --------------------------------- | ------------------------ |
| `TASK_ID`                             | Which task to run                 | `rbac_auth`              |
| `LEAN_BACKEND`                        | `stdin`, `kimina`, or `aeneas`    | `stdin`                  |
| `KIMINA_URL`                          | Kimina server URL                 | `http://localhost:12332` |
| `LEAN_BIN` / `LEAN_CWD` / `LEAN_PATH` | Lean binary paths                 | elan defaults            |
| `API_BASE_URL`                        | LLM API endpoint for inference.py | HF router                |
| `MODEL_NAME`                          | LLM model for inference.py        | Qwen2.5-72B              |
| `HF_TOKEN`                            | Auth token for inference.py       | —                        |
