from __future__ import annotations

from collections.abc import Mapping

from .tasks import Task

TASK_TARGET_SNIPPETS: dict[str, dict[str, str]] = {
    "rbac_auth": {
        "findRole": """
function findRole(roles, name) {
  return roles.find((role) => role.name === name) ?? null;
}
""".strip(),
        "hasDirectPermission": """
function hasDirectPermission(role, resource, action) {
  return (role.permissions ?? []).some(
    (permission) => permission.resource === resource && permission.action === action,
  );
}
""".strip(),
        "canAccess": """
function canAccess(roles, roleName, resource, action, depth = 5) {
  if (depth === 0) {
    return false;
  }

  const role = findRole(roles, roleName);
  if (role == null) {
    return false;
  }

  if (hasDirectPermission(role, resource, action)) {
    return true;
  }

  return (role.inherits ?? []).some((parentName) =>
    canAccess(roles, parentName, resource, action, depth - 1),
  );
}
""".strip(),
    },
    "pricing_engine": {
        "subtotal": """
def subtotal(order):
    return sum(item["unitPrice"] * item["quantity"] for item in order["items"])
""".strip(),
        "taxRateBps": """
TAX_RATES_BPS = {
    "US-CA": 875,
    "US-TX": 625,
    "US-NY": 800,
    "UK": 2000,
}

def taxRateBps(regionId):
    return TAX_RATES_BPS.get(regionId, 0)
""".strip(),
        "couponDiscount": """
def couponDiscount(order):
    sub = subtotal(order)
    rawDiscount = sum(
        (sub * coupon["discountPercent"]) // 100 for coupon in order["coupons"]
    )
    return min(rawDiscount, sub // 2)
""".strip(),
        "loyaltyDiscount": """
def loyaltyDiscount(order):
    sub = subtotal(order)
    return min(order["loyaltyPoints"], sub // 10)
""".strip(),
        "finalPrice": """
def finalPrice(order):
    sub = subtotal(order)
    discount = couponDiscount(order) + loyaltyDiscount(order)
    afterDiscount = sub - discount
    taxAmount = (afterDiscount * taxRateBps(order["regionId"])) // 10000
    return afterDiscount + taxAmount
""".strip(),
    },
    "payment_saga": {
        "transition": """
from functools import reduce

TRANSITIONS = {
    "Idle:Reserve": "Reserved",
    "Reserved:Authorize": "Authorized",
    "Authorized:Capture": "Captured",
    "Captured:Settle": "Settled",
    "Reserved:CompensateReserve": "Compensated",
    "Authorized:CompensateAuthorize": "Compensating",
    "Compensating:CompensateReserve": "Compensated",
    "Captured:CompensateCapture": "Compensating",
}

HAPPY_PATH = ["Reserve", "Authorize", "Capture", "Settle"]

def transition(state, event):
    if event == "Fail":
        return "Failed"
    return TRANSITIONS.get(f"{state}:{event}", state)
""".strip(),
        "runSaga": """
def runSaga(events):
    return reduce(transition, events, "Idle")
""".strip(),
        "isCharged": """
def isCharged(state):
    return state in {"Captured", "Settled"}
""".strip(),
    },
}


def get_target_snippet(task_id: str, function_name: str) -> str:
    return TASK_TARGET_SNIPPETS[task_id][function_name]


def dependency_closure(task: Task, function_name: str) -> list[str]:
    dependencies: set[str] = set()

    def collect(current_name: str) -> None:
        for dependency in task.dependency_graph.get(current_name, []):
            if dependency not in dependencies:
                dependencies.add(dependency)
                collect(dependency)

    collect(function_name)
    function_order = {name: index for index, name in enumerate(task.topo_order)}
    return sorted(dependencies, key=lambda name: function_order[name])


def build_submission_bundle(
    task: Task,
    function_name: str,
    verified_snippets: Mapping[str, str],
    current_snippet: str,
) -> str:
    bundle_parts = [
        verified_snippets[dependency]
        for dependency in dependency_closure(task, function_name)
    ]
    bundle_parts.append(current_snippet)
    return "\n\n".join(bundle_parts).strip()


__all__ = [
    "TASK_TARGET_SNIPPETS",
    "build_submission_bundle",
    "dependency_closure",
    "get_target_snippet",
]
