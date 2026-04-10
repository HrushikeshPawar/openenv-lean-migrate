from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

TASKS_DIR = Path(__file__).resolve().parents[1] / "tasks"
LEAN_DIR = Path(__file__).resolve().parents[1] / "lean"
TASK_SOURCE_DIRECTORIES = {
    "rbac_auth": "rbac",
    "pricing_engine": "pricing",
    "payment_saga": "saga",
}


@dataclass(frozen=True)
class FunctionSpec:
    name: str
    description: str
    lean_fragment: str
    source_fragment: str
    depends_on: list[str]
    is_proof_required: bool = False


@dataclass(frozen=True)
class SampleCase:
    args: tuple[Any, ...]


def _case(*args: Any) -> SampleCase:
    return SampleCase(args=tuple(args))


@dataclass(frozen=True)
class Task:
    task_id: str
    display_name: str
    difficulty: str
    source_language: str
    target_language: str
    lean_spec_module: str
    lean_spec_docs: str
    max_steps: int
    functions: list[FunctionSpec]
    weight_functional: float
    weight_property: float
    weight_proof: float

    @property
    def function_names(self) -> list[str]:
        return [function_spec.name for function_spec in self.functions]

    @property
    def source_files(self) -> list[str]:
        return self.function_names

    @property
    def dependency_graph(self) -> dict[str, list[str]]:
        return {
            function_spec.name: list(function_spec.depends_on)
            for function_spec in self.functions
        }

    @property
    def topo_order(self) -> list[str]:
        function_order = {name: index for index, name in enumerate(self.function_names)}
        dependents: dict[str, set[str]] = {name: set() for name in self.function_names}
        in_degree = {name: 0 for name in self.function_names}

        for function_name, dependencies in self.dependency_graph.items():
            in_degree[function_name] = len(dependencies)
            for dependency in dependencies:
                dependents.setdefault(dependency, set()).add(function_name)

        ready = [name for name, degree in in_degree.items() if degree == 0]
        ready.sort(key=lambda function_name: function_order[function_name])

        ordered: list[str] = []
        while ready:
            current = ready.pop(0)
            ordered.append(current)
            for dependent in dependents.get(current, set()):
                in_degree[dependent] -= 1
                if (
                    in_degree[dependent] == 0
                    and dependent not in ordered
                    and dependent not in ready
                ):
                    ready.append(dependent)
            ready.sort(key=lambda function_name: function_order[function_name])

        if len(ordered) != len(self.function_names):
            return self.function_names
        return ordered

    def lean_spec_full(self) -> str:
        spec_file = LEAN_DIR / f"{self.lean_spec_module}.lean"
        if spec_file.exists():
            return spec_file.read_text()
        return f"-- Missing Lean spec: {spec_file}\n"

    def get_function(self, name: str) -> FunctionSpec | None:
        for function_spec in self.functions:
            if function_spec.name == name:
                return function_spec
        return None

    @property
    def sample_inputs(self) -> dict[str, list[SampleCase]]:
        return TASK_SAMPLE_INPUTS.get(self.task_id, {})


def _load_source(task_id: str, filename: str) -> str:
    source_directory = TASK_SOURCE_DIRECTORIES.get(task_id, task_id)
    source_path = TASKS_DIR / source_directory / filename
    if source_path.exists():
        return source_path.read_text()
    return f"# Missing source file: {source_path}\n"


def _build_rbac_task() -> Task:
    _source_text = _load_source("rbac_auth", "source.py")
    functions = [
        FunctionSpec(
            name="findRole",
            description="Look up a role by name from the role map. Return None if not found.",
            lean_fragment="""def findRole (roles : RoleMap) (name : String) : Option Role :=
  roles.find? (fun role => role.name == name)""",
            source_fragment="""def find_role(roles: list[dict], name: str) -> dict | None:
    return next((role for role in roles if role[\"name\"] == name), None)""",
            depends_on=[],
        ),
        FunctionSpec(
            name="hasDirectPermission",
            description="Check if a role has a specific resource/action permission directly, without inheritance traversal.",
            lean_fragment="""def hasDirectPermission (role : Role) (resource action : String) : Bool :=
  role.permissions.any (fun permission => permission.resource == resource && permission.action == action)""",
            source_fragment="""def has_direct_permission(role: dict, resource: str, action: str) -> bool:
    return any(
        permission[\"resource\"] == resource and permission[\"action\"] == action
        for permission in role.get(\"permissions\", [])
    )""",
            depends_on=[],
        ),
        FunctionSpec(
            name="canAccess",
            description="Check permission with role inheritance up to depth 5.",
            lean_fragment="""def canAccess (roles : RoleMap) (roleName resource action : String) (depth : Nat := 5) : Bool :=
  match depth, findRole roles roleName with
  | 0, _ => false
  | _, none => false
  | n + 1, some role =>
    hasDirectPermission role resource action ||
    role.inherits.any (fun parentName =>
      canAccess roles parentName resource action n)""",
            source_fragment="""def can_access(roles, role_name, resource, action, depth=5):
    if depth == 0:
        return False
    role = find_role(roles, role_name)
    if role is None:
        return False
    if has_direct_permission(role, resource, action):
        return True
    return any(
        can_access(roles, parent_name, resource, action, depth - 1)
        for parent_name in role.get(\"inherits\", [])
    )""",
            depends_on=["findRole", "hasDirectPermission"],
        ),
    ]

    return Task(
        task_id="rbac_auth",
        display_name="RBAC Authorization Engine",
        difficulty="easy",
        source_language="python",
        target_language="typescript",
        lean_spec_module="AuthSpec",
        lean_spec_docs="Migrate a Python RBAC engine to TypeScript. Preserve role lookup, direct permission checks, and bounded inheritance traversal.",
        max_steps=15,
        functions=functions,
        weight_functional=1.0,
        weight_property=0.0,
        weight_proof=0.0,
    )


def _build_pricing_task() -> Task:
    _source_text = _load_source("pricing_engine", "source.js")
    functions = [
        FunctionSpec(
            name="subtotal",
            description="Sum of unit price times quantity for all line items.",
            lean_fragment="""def subtotal (order : Order) : Int :=
  order.items.foldl (fun total item =>
    total + item.unitPrice * item.quantity) 0""",
            source_fragment="""function subtotal(order) {
  return order.items.reduce(
    (total, item) => total + item.unitPrice * item.quantity,
    0,
  );
}""",
            depends_on=[],
        ),
        FunctionSpec(
            name="taxRateBps",
            description="Return the tax rate in basis points for a region.",
            lean_fragment="""def taxRateBps : String → Nat
  | \"US-CA\" => 875
  | \"US-TX\" => 625
  | \"US-NY\" => 800
  | \"UK\" => 2000
  | _ => 0""",
            source_fragment="""const TAX_RATES_BPS = {
  \"US-CA\": 875,
  \"US-TX\": 625,
  \"US-NY\": 800,
  UK: 2000,
};

function taxRateBps(regionId) {
  return TAX_RATES_BPS[regionId] ?? 0;
}""",
            depends_on=[],
        ),
        FunctionSpec(
            name="couponDiscount",
            description="Coupon discount capped at 50 percent of subtotal.",
            lean_fragment="""def couponDiscount (order : Order) : Int :=
  let sub := subtotal order
  let rawDiscount := order.coupons.foldl (fun total coupon =>
    total + (sub * coupon.discountPercent / 100)) 0
  min rawDiscount (sub / 2)""",
            source_fragment="""function couponDiscount(order) {
  const sub = subtotal(order);
  const rawDiscount = order.coupons.reduce(
    (total, coupon) => total + Math.floor((sub * coupon.discountPercent) / 100),
    0,
  );
  return Math.min(rawDiscount, Math.floor(sub / 2));
}""",
            depends_on=["subtotal"],
        ),
        FunctionSpec(
            name="loyaltyDiscount",
            description="Loyalty points discount capped at 10 percent of subtotal.",
            lean_fragment="""def loyaltyDiscount (order : Order) : Int :=
  let sub := subtotal order
  min (order.loyaltyPoints : Int) (sub / 10)""",
            source_fragment="""function loyaltyDiscount(order) {
  const sub = subtotal(order);
  return Math.min(order.loyaltyPoints, Math.floor(sub / 10));
}""",
            depends_on=["subtotal"],
        ),
        FunctionSpec(
            name="finalPrice",
            description="Final price after discounts and tax.",
            lean_fragment="""def finalPrice (order : Order) : Int :=
  subtotal order - totalDiscount order + tax order""",
            source_fragment="""function finalPrice(order) {
  const sub = subtotal(order);
  const discount = couponDiscount(order) + loyaltyDiscount(order);
  const afterDiscount = sub - discount;
  const taxAmount = Math.floor((afterDiscount * taxRateBps(order.regionId)) / 10000);
  return afterDiscount + taxAmount;
}""",
            depends_on=["subtotal", "couponDiscount", "loyaltyDiscount", "taxRateBps"],
        ),
    ]

    return Task(
        task_id="pricing_engine",
        display_name="E-Commerce Pricing Engine",
        difficulty="medium",
        source_language="javascript",
        target_language="python",
        lean_spec_module="PricingSpec",
        lean_spec_docs="Migrate a JavaScript pricing engine to Python. Use integer cents only. Preserve subtotal, discounts, and region tax handling.",
        max_steps=25,
        functions=functions,
        weight_functional=0.7,
        weight_property=0.3,
        weight_proof=0.0,
    )


def _build_saga_task() -> Task:
    _source_text = _load_source("payment_saga", "source.js")
    functions = [
        FunctionSpec(
            name="transition",
            description="Pure state transition function for the payment saga.",
            lean_fragment="""def transition (state : SagaState) (event : SagaEvent) : SagaState :=
  match state, event with
  | .Idle, .Reserve => .Reserved
  | .Reserved, .Authorize => .Authorized
  | .Authorized, .Capture => .Captured
  | .Captured, .Settle => .Settled
  | .Reserved, .CompensateReserve => .Compensated
  | .Authorized, .CompensateAuthorize => .Compensating
  | .Compensating, .CompensateReserve => .Compensated
  | .Captured, .CompensateCapture => .Compensating
  | _, .Fail => .Failed
  | current, _ => current""",
            source_fragment="""function transition(state, event) {
  const key = `${state}:${event}`;
  const transitions = {
    \"Idle:Reserve\": \"Reserved\",
    \"Reserved:Authorize\": \"Authorized\",
    \"Authorized:Capture\": \"Captured\",
    \"Captured:Settle\": \"Settled\",
    \"Reserved:CompensateReserve\": \"Compensated\",
    \"Authorized:CompensateAuthorize\": \"Compensating\",
    \"Compensating:CompensateReserve\": \"Compensated\",
    \"Captured:CompensateCapture\": \"Compensating\",
  };
  if (event === \"Fail\") {
    return \"Failed\";
  }
  return transitions[key] ?? state;
}""",
            depends_on=[],
        ),
        FunctionSpec(
            name="runSaga",
            description="Fold a sequence of events into the final saga state.",
            lean_fragment="""def runSaga (events : List SagaEvent) : SagaState :=
  events.foldl transition .Idle""",
            source_fragment="""function runSaga(events) {
  return events.reduce(transition, \"Idle\");
}""",
            depends_on=["transition"],
        ),
        FunctionSpec(
            name="isCharged",
            description="Return true when the saga is in a charged state.",
            lean_fragment="""def isCharged (state : SagaState) : Bool :=
  match state with
  | .Captured | .Settled => true
  | _ => false""",
            source_fragment="""function isCharged(state) {
  return state === \"Captured\" || state === \"Settled\";
}""",
            depends_on=[],
        ),
        FunctionSpec(
            name="no_double_charge_proof",
            description="Formal proof that the happy path reaches Settled and is charged exactly once.",
            lean_fragment="""theorem no_double_charge :
    runSaga happyPath = .Settled ∧ isCharged (runSaga happyPath) = true := by
  constructor
  · exact happy_path_settles
  · rw [happy_path_settles]
    simp [isCharged]""",
            source_fragment="# Formal proof task; no runtime source equivalent.",
            depends_on=["transition", "runSaga", "isCharged"],
            is_proof_required=True,
        ),
    ]

    return Task(
        task_id="payment_saga",
        display_name="Payment Saga State Machine",
        difficulty="hard",
        source_language="javascript",
        target_language="python",
        lean_spec_module="SagaSpec",
        lean_spec_docs="Migrate an Express payment saga to Python/FastAPI and prove the no_double_charge theorem for the happy path.",
        max_steps=40,
        functions=functions,
        weight_functional=0.5,
        weight_property=0.2,
        weight_proof=0.3,
    )


_TASKS: dict[str, Task] = {
    "rbac_auth": _build_rbac_task(),
    "pricing_engine": _build_pricing_task(),
    "payment_saga": _build_saga_task(),
}


def _permission(resource: str, action: str) -> dict[str, str]:
    return {"resource": resource, "action": action}


def _role(
    name: str,
    permissions: list[dict[str, str]] | None = None,
    inherits: list[str] | None = None,
) -> dict[str, object]:
    return {
        "name": name,
        "permissions": permissions or [],
        "inherits": inherits or [],
    }


def _item(sku: str, quantity: int, unit_price: int) -> dict[str, object]:
    return {"sku": sku, "quantity": quantity, "unitPrice": unit_price}


def _coupon(code: str, discount_percent: int) -> dict[str, object]:
    return {"code": code, "discountPercent": discount_percent}


def _order(
    items: list[dict[str, object]],
    coupons: list[dict[str, object]],
    region_id: str,
    loyalty_points: int,
) -> dict[str, object]:
    return {
        "items": items,
        "coupons": coupons,
        "regionId": region_id,
        "loyaltyPoints": loyalty_points,
    }


RBAC_VIEWER = _role("viewer", [_permission("reports", "read")])
RBAC_EDITOR = _role(
    "editor",
    [_permission("reports", "write")],
    ["viewer"],
)
RBAC_ADMIN = _role(
    "admin",
    [_permission("billing", "write")],
    ["editor"],
)
RBAC_AUDITOR = _role(
    "auditor",
    [_permission("reports", "read"), _permission("billing", "read")],
    ["viewer"],
)
RBAC_MANAGER = _role(
    "manager",
    [_permission("reports", "approve")],
    ["editor", "auditor"],
)
RBAC_GUEST = _role("guest")
RBAC_CONTRACTOR = _role(
    "contractor",
    [_permission("reports", "read")],
)
RBAC_CYCLE_A = _role("cycle-a", [], ["cycle-b"])
RBAC_CYCLE_B = _role("cycle-b", [_permission("billing", "write")], ["cycle-a"])

RBAC_FULL_ROLES = [
    RBAC_VIEWER,
    RBAC_EDITOR,
    RBAC_ADMIN,
    RBAC_AUDITOR,
    RBAC_MANAGER,
    RBAC_GUEST,
    RBAC_CONTRACTOR,
]
RBAC_DUPLICATE_ROLES = [
    RBAC_VIEWER,
    _role(
        "viewer",
        [_permission("reports", "read"), _permission("reports", "archive")],
    ),
    RBAC_ADMIN,
]
RBAC_CYCLIC_ROLES = [RBAC_CYCLE_A, RBAC_CYCLE_B]

PRICING_ORDERS = [
    _order([], [], "US-CA", 0),
    _order([_item("sku-1", 1, 1000)], [], "US-CA", 0),
    _order(
        [_item("sku-1", 2, 500), _item("sku-2", 1, 300)],
        [_coupon("TEN", 10)],
        "US-TX",
        50,
    ),
    _order(
        [_item("sku-1", 4, 250)],
        [_coupon("TWENTYFIVE", 25), _coupon("THIRTY", 30)],
        "UK",
        20,
    ),
    _order([_item("sku-1", 10, 100)], [], "US-NY", 200),
    _order(
        [_item("sku-1", 3, 333), _item("sku-2", 2, 111)],
        [_coupon("HALF", 50)],
        "US-CA",
        0,
    ),
    _order([_item("sku-1", 0, 999), _item("sku-2", 1, 250)], [], "EU", 0),
    _order(
        [_item("sku-1", 3, 333)],
        [_coupon("FIFTEEN", 15)],
        "US-TX",
        5,
    ),
    _order(
        [_item("sku-1", 1, 1000)],
        [_coupon("FIVE", 5), _coupon("FIVE2", 5), _coupon("FIVE3", 5)],
        "US-CA",
        0,
    ),
    _order(
        [_item("sku-1", 5, 400), _item("sku-2", 2, 125)],
        [_coupon("EIGHT", 8)],
        "UK",
        60,
    ),
]

SAGA_TRANSITION_CASES = [
    _case("Idle", "Reserve"),
    _case("Reserved", "Authorize"),
    _case("Authorized", "Capture"),
    _case("Captured", "Settle"),
    _case("Reserved", "CompensateReserve"),
    _case("Authorized", "CompensateAuthorize"),
    _case("Compensating", "CompensateReserve"),
    _case("Captured", "CompensateCapture"),
    _case("Settled", "Fail"),
    _case("Idle", "Authorize"),
]

SAGA_RUN_CASES = [
    _case([]),
    _case(["Reserve"]),
    _case(["Reserve", "Authorize"]),
    _case(["Reserve", "Authorize", "Capture"]),
    _case(["Reserve", "Authorize", "Capture", "Settle"]),
    _case(["Reserve", "Fail"]),
    _case(["Fail"]),
    _case(["Reserve", "CompensateReserve"]),
    _case(["Reserve", "Authorize", "CompensateAuthorize", "CompensateReserve"]),
    _case(
        ["Reserve", "Authorize", "Capture", "CompensateCapture", "CompensateReserve"]
    ),
]

SAGA_CHARGED_CASES = [
    _case("Idle"),
    _case("Reserved"),
    _case("Authorized"),
    _case("Captured"),
    _case("Settled"),
    _case("Compensating"),
    _case("Compensated"),
    _case("Failed"),
    _case("Captured"),
    _case("Settled"),
]

TASK_SAMPLE_INPUTS: dict[str, dict[str, list[SampleCase]]] = {
    "rbac_auth": {
        "findRole": [
            _case(RBAC_FULL_ROLES, "viewer"),
            _case(RBAC_FULL_ROLES, "admin"),
            _case(RBAC_FULL_ROLES, "auditor"),
            _case(RBAC_FULL_ROLES, "manager"),
            _case(RBAC_FULL_ROLES, "guest"),
            _case(RBAC_FULL_ROLES, "missing"),
            _case([RBAC_VIEWER, RBAC_EDITOR, RBAC_ADMIN], "auditor"),
            _case([RBAC_ADMIN, RBAC_VIEWER], "viewer"),
            _case([], "viewer"),
            _case(RBAC_DUPLICATE_ROLES, "viewer"),
        ],
        "hasDirectPermission": [
            _case(RBAC_VIEWER, "reports", "read"),
            _case(RBAC_VIEWER, "reports", "write"),
            _case(RBAC_EDITOR, "reports", "write"),
            _case(RBAC_EDITOR, "reports", "read"),
            _case(RBAC_ADMIN, "billing", "write"),
            _case(RBAC_ADMIN, "reports", "read"),
            _case(RBAC_AUDITOR, "billing", "read"),
            _case(RBAC_GUEST, "reports", "read"),
            _case(RBAC_MANAGER, "reports", "approve"),
            _case(RBAC_MANAGER, "billing", "write"),
        ],
        "canAccess": [
            _case(RBAC_FULL_ROLES, "admin", "reports", "read", 5),
            _case(RBAC_FULL_ROLES, "admin", "billing", "write", 5),
            _case(RBAC_FULL_ROLES, "viewer", "billing", "write", 5),
            _case(RBAC_FULL_ROLES, "editor", "reports", "read", 5),
            _case(RBAC_FULL_ROLES, "editor", "reports", "write", 5),
            _case(RBAC_FULL_ROLES, "guest", "reports", "read", 5),
            _case(RBAC_FULL_ROLES, "auditor", "billing", "read", 5),
            _case(RBAC_FULL_ROLES, "manager", "reports", "read", 5),
            _case(RBAC_FULL_ROLES, "admin", "reports", "read", 0),
            _case(RBAC_CYCLIC_ROLES, "cycle-a", "billing", "write", 5),
        ],
    },
    "pricing_engine": {
        "subtotal": [_case(order) for order in PRICING_ORDERS],
        "taxRateBps": [
            _case("US-CA"),
            _case("US-TX"),
            _case("US-NY"),
            _case("UK"),
            _case("EU"),
            _case(""),
            _case("us-ca"),
            _case("CA"),
            _case("US-CA"),
            _case("US-SW"),
        ],
        "couponDiscount": [_case(order) for order in PRICING_ORDERS],
        "loyaltyDiscount": [_case(order) for order in PRICING_ORDERS],
        "finalPrice": [_case(order) for order in PRICING_ORDERS],
    },
    "payment_saga": {
        "transition": [_case(*case.args) for case in SAGA_TRANSITION_CASES],
        "runSaga": [_case(*case.args) for case in SAGA_RUN_CASES],
        "isCharged": [_case(*case.args) for case in SAGA_CHARGED_CASES],
        "no_double_charge_proof": [],
    },
}


def get_task(task_id: str) -> Task:
    try:
        return _TASKS[task_id]
    except KeyError as error:
        available_tasks = ", ".join(sorted(_TASKS))
        raise ValueError(
            f"Unknown task: {task_id}. Available tasks: {available_tasks}"
        ) from error


def list_tasks() -> list[dict[str, object]]:
    return [
        {
            "task_id": task.task_id,
            "display_name": task.display_name,
            "difficulty": task.difficulty,
            "max_steps": task.max_steps,
            "num_functions": len(task.functions),
        }
        for task in _TASKS.values()
    ]
