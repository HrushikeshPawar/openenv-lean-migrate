"""Verification IR: parse submitted code, run sample cases, generate Lean mirror.

The two-stage pipeline works as follows:
  1. _parse_provenance() validates syntax and extracts function arity via the
     language-specific parser (Python AST / TypeScript tree-sitter / Rust cargo).
  2. run_candidate_tests() executes the submission against sample cases and
     records a behavior digest (SHA-256 of expected vs. actual outputs).
  3. _render_lean_mirror() generates a Lean source file in the `Candidate`
     namespace.  Each sample case becomes a `native_decide` theorem, giving the
     Lean compiler a closed equality it can check without a full proof.
  4. The caller (env/state.py) feeds the generated code to the Lean backend.
"""

from __future__ import annotations

import hashlib
import json
import re
import textwrap
from dataclasses import dataclass
from typing import Any

from .grader import (
    TestRunResult,
    build_lean_sample_checks,
    oracle_result,
    run_candidate_tests,
)
from .submission_parsers import CodeProvenanceIR, build_submission_provenance
from .target_snippets import dependency_closure
from .tasks import FunctionSpec, SampleCase, Task


@dataclass(frozen=True)
class BehaviorSummary:
    task_id: str
    function_name: str
    target_language: str
    arity: int
    sample_count: int
    passed_count: int
    behavior_digest: str


@dataclass(frozen=True)
class VerificationIRResult:
    ready: bool
    feedback: str
    provenance: CodeProvenanceIR | None
    submission_summary: BehaviorSummary | None
    expected_summary: BehaviorSummary | None
    lean_code: str | None
    run_result: TestRunResult | None = None


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=repr, separators=(",", ":"))


def _stable_digest(value: Any) -> str:
    return _sha256_text(_canonical_json(value))


def _parse_provenance(
    task: Task, function_spec: FunctionSpec, submission_code: str
) -> CodeProvenanceIR:
    return build_submission_provenance(task, function_spec, submission_code)


def _build_summary(
    task: Task,
    function_spec: FunctionSpec,
    sample_cases: list[SampleCase],
    case_results: list[Any],
    passed_count: int,
) -> BehaviorSummary:
    behavior_payload = []
    for index, (case, case_result) in enumerate(
        zip(sample_cases, case_results, strict=True), start=1
    ):
        behavior_payload.append(
            {
                "index": index,
                "args": list(case.args),
                "expected": getattr(case_result, "expected", None),
                "actual": (
                    case_result.actual
                    if getattr(case_result, "actual", None) is not None
                    else None
                ),
                "passed": bool(getattr(case_result, "passed", False)),
                "error": getattr(case_result, "error", None),
            }
        )

    return BehaviorSummary(
        task_id=task.task_id,
        function_name=function_spec.name,
        target_language=task.target_language,
        arity=len(sample_cases[0].args) if sample_cases else 0,
        sample_count=len(sample_cases),
        passed_count=passed_count,
        behavior_digest=_stable_digest(behavior_payload),
    )


def _build_expected_summary(task: Task, function_spec: FunctionSpec) -> BehaviorSummary:
    sample_cases = task.sample_inputs.get(function_spec.name, [])
    behavior_payload = []
    for index, case in enumerate(sample_cases, start=1):
        expected_value = oracle_result(task.task_id, function_spec.name, case.args)
        behavior_payload.append(
            {
                "index": index,
                "args": list(case.args),
                "expected": expected_value,
                "actual": expected_value,
                "passed": True,
                "error": None,
            }
        )

    return BehaviorSummary(
        task_id=task.task_id,
        function_name=function_spec.name,
        target_language=task.target_language,
        arity=len(sample_cases[0].args) if sample_cases else 0,
        sample_count=len(sample_cases),
        passed_count=len(sample_cases),
        behavior_digest=_stable_digest(behavior_payload),
    )


def _lean_string(value: str) -> str:
    return json.dumps(value)


def _render_rbac_lean_definition(function_name: str) -> str:
    if function_name == "findRole":
        return textwrap.dedent(
            """
                        -- Lean models role lookup as a pure search over the role map.
                        -- Option records the fact that the role can be absent.
                        def findRole (roles : AuthSpec.RoleMap) (name : String) : Option AuthSpec.Role :=
              roles.find? (fun role => role.name == name)
            """
        ).strip()

    if function_name == "hasDirectPermission":
        return textwrap.dedent(
            """
                        -- Lean uses any over the permission list because one direct match is enough.
                        def hasDirectPermission (role : AuthSpec.Role) (resource action : String) : Bool :=
              role.permissions.any (fun permission =>
                permission.resource == resource && permission.action == action)
            """
        ).strip()

    if function_name == "canAccess":
        return textwrap.dedent(
            """
                        -- Lean makes the recursion depth explicit so the bounded search stays total.
                        -- The helper keeps the public API small while matching the runtime default depth.
                        def canAccessAux (roles : AuthSpec.RoleMap) (roleName resource action : String) : Nat → Bool
              | 0 => false
              | n + 1 =>
                                match findRole roles roleName with
                | none => false
                | some role =>
                                    hasDirectPermission role resource action ||
                                    role.inherits.any (fun parentName =>
                                        canAccessAux roles parentName resource action n)

                        def canAccess (roles : AuthSpec.RoleMap) (roleName resource action : String) (depth : Nat) : Bool :=
                            canAccessAux roles roleName resource action depth
            """
        ).strip()

    raise ValueError(f"Unsupported RBAC function '{function_name}'.")


def _render_pricing_lean_definition(function_name: str) -> str:
    if function_name == "subtotal":
        return textwrap.dedent(
            """
                        -- Lean folds the line items because subtotal is a pure accumulation.
                        -- Integer arithmetic matches the source rule exactly.
                        def subtotal (order : PricingSpec.Order) : Int :=
              order.items.foldl (fun acc item =>
                acc + item.unitPrice * item.quantity) 0
            """
        ).strip()

    if function_name == "taxRateBps":
        return textwrap.dedent(
            """
            -- Lean pattern matches the finite region table so the default zero rate is explicit.
            def taxRateBps : String → Nat
              | "US-CA" => 875
              | "US-TX" => 625
              | "US-NY" => 800
              | "UK" => 2000
              | _ => 0
            """
        ).strip()

    if function_name == "couponDiscount":
        return textwrap.dedent(
            """
                        -- Lean computes subtotal first because every coupon is capped against the same base.
                        -- The final min keeps the discount within the half-subtotal ceiling.
                        def couponDiscount (order : PricingSpec.Order) : Int :=
                            let sub := subtotal order
              let rawDiscount := order.coupons.foldl (fun acc coupon =>
                acc + (sub * coupon.discountPercent / 100)) 0
              min rawDiscount (sub / 2)
            """
        ).strip()

    if function_name == "loyaltyDiscount":
        return textwrap.dedent(
            """
                        -- Lean clamps loyalty points against the ten percent ceiling of subtotal.
                        def loyaltyDiscount (order : PricingSpec.Order) : Int :=
                            let sub := subtotal order
              min (order.loyaltyPoints : Int) (sub / 10)
            """
        ).strip()

    if function_name == "finalPrice":
        return textwrap.dedent(
            """
                        -- Lean combines subtotal, discounts, and tax in one expression so the pricing order stays obvious.
                        def finalPrice (order : PricingSpec.Order) : Int :=
                            let sub := subtotal order
                            let discount := couponDiscount order + loyaltyDiscount order
              let afterDiscount := sub - discount
                            let taxAmount := afterDiscount * (taxRateBps order.regionId : Int) / 10000
              afterDiscount + taxAmount
            """
        ).strip()

    raise ValueError(f"Unsupported pricing function '{function_name}'.")


def _render_saga_lean_definition(function_name: str) -> str:
    if function_name == "transition":
        return textwrap.dedent(
            """
                        -- Lean uses an exhaustive match so every state/event pair is handled explicitly.
                        -- The fallback keeps invalid events as no-ops, which matches the runtime machine.
                        def transition (state : SagaSpec.SagaState) (event : SagaSpec.SagaEvent) : SagaSpec.SagaState :=
                            match state, event with
                            | SagaSpec.SagaState.Idle, SagaSpec.SagaEvent.Reserve => SagaSpec.SagaState.Reserved
                            | SagaSpec.SagaState.Reserved, SagaSpec.SagaEvent.Authorize => SagaSpec.SagaState.Authorized
                            | SagaSpec.SagaState.Authorized, SagaSpec.SagaEvent.Capture => SagaSpec.SagaState.Captured
                            | SagaSpec.SagaState.Captured, SagaSpec.SagaEvent.Settle => SagaSpec.SagaState.Settled
                            | SagaSpec.SagaState.Reserved, SagaSpec.SagaEvent.CompensateReserve => SagaSpec.SagaState.Compensated
                            | SagaSpec.SagaState.Authorized, SagaSpec.SagaEvent.CompensateAuthorize => SagaSpec.SagaState.Compensating
                            | SagaSpec.SagaState.Compensating, SagaSpec.SagaEvent.CompensateReserve => SagaSpec.SagaState.Compensated
                            | SagaSpec.SagaState.Captured, SagaSpec.SagaEvent.CompensateCapture => SagaSpec.SagaState.Compensating
                            | _, SagaSpec.SagaEvent.Fail => SagaSpec.SagaState.Failed
                            | state, _ => state
            """
        ).strip()

    if function_name == "runSaga":
        return textwrap.dedent(
            """
                        -- Lean folds the event list from Idle because the saga is a pure state transformer.
                        def runSaga (events : List SagaSpec.SagaEvent) : SagaSpec.SagaState :=
                            events.foldl transition SagaSpec.SagaState.Idle
            """
        ).strip()

    if function_name == "isCharged":
        return textwrap.dedent(
            """
                        -- Lean exposes the charged predicate directly so later proofs can reuse it without wrappers.
                        def isCharged (state : SagaSpec.SagaState) : Bool :=
                            match state with
                            | SagaSpec.SagaState.Captured | SagaSpec.SagaState.Settled => true
                            | _ => false
            """
        ).strip()

    raise ValueError(f"Unsupported saga function '{function_name}'.")


def _render_lean_definition(task: Task, function_name: str) -> str:
    function_spec = task.get_function(function_name)
    if function_spec is None:
        raise ValueError(
            f"Unsupported function '{function_name}' for task '{task.task_id}'."
        )
    return textwrap.dedent(function_spec.lean_fragment).strip()


_DEF_DECL_PATTERN = re.compile(r"^\s*(def|abbrev|theorem|lemma|noncomputable def)\s+")


def _qualify_definition_references(
    definition_text: str, definition_names: list[str], namespace: str
) -> str:
    if len(definition_names) == 0:
        return definition_text

    lines = definition_text.splitlines()
    if len(lines) <= 1:
        return definition_text

    name_pattern = re.compile(
        r"\b(" + "|".join(re.escape(name) for name in definition_names) + r")\b"
    )
    qualified_lines = []
    for line in lines:
        # Skip qualification on definition header lines (def/abbrev/theorem/lemma);
        # qualifying the name after `def` inside a namespace would double-qualify it.
        if _DEF_DECL_PATTERN.match(line):
            qualified_lines.append(line)
        else:
            qualified_lines.append(
                name_pattern.sub(lambda match: f"{namespace}.{match.group(1)}", line)
            )
    return "\n".join(qualified_lines)


def _render_lean_mirror(
    task: Task, function_spec: FunctionSpec, provenance: CodeProvenanceIR
) -> str:
    header_block = textwrap.dedent(
        f"""
        -- Auto-generated verification IR.
        -- Lean is used here because it turns the verified behavior into a proof-checkable mirror.
        -- The dependency definitions come first so the target definition stays closed over earlier business rules.
        -- The sample examples below turn runtime oracle cases into concrete Lean obligations.
        -- parser: {provenance.parser}
        -- function: {provenance.function_name}
        -- signature: {provenance.normalized_signature or "(unavailable)"}
        -- body_hash: {provenance.normalized_body_hash or "(unavailable)"}
        -- source_digest: {provenance.source_digest}
        """
    ).strip()

    candidate_namespace = "Candidate"
    definition_names = dependency_closure(task, function_spec.name) + [
        function_spec.name
    ]
    qualified_definitions = [
        _qualify_definition_references(
            _render_lean_definition(task, definition_name),
            definition_names,
            candidate_namespace,
        )
        for definition_name in definition_names
    ]
    definition_block = "\n\n".join(
        [f"open {task.lean_spec_module}", f"namespace {candidate_namespace}"]
        + qualified_definitions
        + [f"end {candidate_namespace}"]
    )

    sample_checks = build_lean_sample_checks(
        task, function_spec, call_namespace=candidate_namespace
    )
    checks_block = "\n\n".join(sample_checks)

    return "\n\n".join(
        block
        for block in [header_block, definition_block, checks_block]
        if block.strip()
    )


def build_verification_ir(
    task: Task, function_spec: FunctionSpec, submission_code: str
) -> VerificationIRResult:
    sample_cases = task.sample_inputs.get(function_spec.name, [])
    provenance = _parse_provenance(task, function_spec, submission_code)
    if not provenance.parse_ok:
        return VerificationIRResult(
            ready=False,
            feedback=(
                f"IR parse failed for '{function_spec.name}'.\n"
                f"Parser: {provenance.parser}\n"
                f"Error: {provenance.parse_error}"
            ),
            provenance=provenance,
            submission_summary=None,
            expected_summary=None,
            lean_code=None,
        )

    if (
        provenance.arity is not None
        and sample_cases
        and provenance.arity != len(sample_cases[0].args)
    ):
        expected_arity = len(sample_cases[0].args)
        return VerificationIRResult(
            ready=False,
            feedback=(
                f"IR signature mismatch for '{function_spec.name}'.\n"
                f"Parsed arity: {provenance.arity}\n"
                f"Expected arity: {expected_arity}\n"
                f"Signature: {provenance.normalized_signature}"
            ),
            provenance=provenance,
            submission_summary=None,
            expected_summary=None,
            lean_code=None,
        )

    run_result = run_candidate_tests(task, function_spec, submission_code)
    if run_result.case_results is None or len(run_result.case_results) != len(
        sample_cases
    ):
        return VerificationIRResult(
            ready=False,
            feedback=run_result.feedback,
            provenance=provenance,
            submission_summary=None,
            expected_summary=None,
            lean_code=None,
            run_result=run_result,
        )

    submission_summary = _build_summary(
        task,
        function_spec,
        sample_cases,
        run_result.case_results,
        run_result.tests_passed,
    )
    expected_summary = _build_expected_summary(task, function_spec)
    lean_code = _render_lean_mirror(task, function_spec, provenance)

    ready = (
        run_result.passed
        and submission_summary.behavior_digest == expected_summary.behavior_digest
        and submission_summary.arity == expected_summary.arity
    )
    feedback_lines = [
        f"IR built for '{function_spec.name}':",
        f"  parser={provenance.parser}",
        f"  signature={provenance.normalized_signature}",
        f"  arity={provenance.arity}",
        f"  body_hash={provenance.normalized_body_hash}",
        f"  behavior_digest={submission_summary.behavior_digest}",
        f"  samples={run_result.tests_passed}/{run_result.tests_total}",
        f"  lean_checks={len(sample_cases)}",
    ]
    if not run_result.passed:
        feedback_lines.append("  runtime validation failed before Lean verification.")
        failing_cases: list[str] = []
        if run_result.case_results is not None:
            for index, (case, case_result) in enumerate(
                zip(sample_cases, run_result.case_results, strict=True), start=1
            ):
                if case_result.passed:
                    continue
                if case_result.error:
                    failing_cases.append(
                        f"    {index}. args={list(case.args)} expected={case_result.expected!r} error={case_result.error}"
                    )
                else:
                    failing_cases.append(
                        f"    {index}. args={list(case.args)} expected={case_result.expected!r} actual={case_result.actual!r}"
                    )
                if len(failing_cases) == 3:
                    break
        if failing_cases:
            feedback_lines.append("  sample mismatches:")
            feedback_lines.extend(failing_cases)
    elif submission_summary.behavior_digest != expected_summary.behavior_digest:
        feedback_lines.append("  behavior digest mismatch against expected summary.")

    return VerificationIRResult(
        ready=ready,
        feedback="\n".join(feedback_lines),
        provenance=provenance,
        submission_summary=submission_summary,
        expected_summary=expected_summary,
        lean_code=lean_code if ready else None,
        run_result=run_result,
    )


__all__ = [
    "CodeProvenanceIR",
    "BehaviorSummary",
    "VerificationIRResult",
    "build_verification_ir",
]
