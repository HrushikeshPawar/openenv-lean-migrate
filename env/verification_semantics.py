from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class FunctionSemantics:
    oracle: Callable[[tuple[Any, ...]], Any]
    lean_value: Callable[[Any], str]
    lean_call: Callable[[tuple[Any, ...]], str]


def _lean_string(value: str) -> str:
    return json.dumps(value)


def _lean_bool(value: bool) -> str:
    return "true" if value else "false"


def _lean_int(value: int) -> str:
    return str(int(value))


def _lean_list(items: list[str]) -> str:
    return "[" + ", ".join(items) + "]"


def _lean_permission(permission: dict[str, Any]) -> str:
    return (
        "{ resource := "
        + _lean_string(str(permission["resource"]))
        + ", action := "
        + _lean_string(str(permission["action"]))
        + " }"
    )


def _lean_role(role: dict[str, Any]) -> str:
    permissions = _lean_list(
        [_lean_permission(permission) for permission in role.get("permissions", [])]
    )
    inherits = _lean_list([_lean_string(name) for name in role.get("inherits", [])])
    return (
        "{ name := "
        + _lean_string(str(role["name"]))
        + ", permissions := "
        + permissions
        + ", inherits := "
        + inherits
        + " }"
    )


def _lean_role_list(roles: list[dict[str, Any]]) -> str:
    return _lean_list([_lean_role(role) for role in roles])


def _lean_option_role(role: dict[str, Any] | None) -> str:
    if role is None:
        return "none"
    return "some (" + _lean_role(role) + " : AuthSpec.Role)"


def _lean_item(item: dict[str, Any]) -> str:
    return (
        "{ sku := "
        + _lean_string(str(item["sku"]))
        + ", quantity := "
        + _lean_int(int(item["quantity"]))
        + ", unitPrice := "
        + _lean_int(int(item["unitPrice"]))
        + " }"
    )


def _lean_coupon(coupon: dict[str, Any]) -> str:
    return (
        "{ code := "
        + _lean_string(str(coupon["code"]))
        + ", discountPercent := "
        + _lean_int(int(coupon["discountPercent"]))
        + " }"
    )


def _lean_order(order: dict[str, Any]) -> str:
    items = _lean_list([_lean_item(item) for item in order.get("items", [])])
    coupons = _lean_list([_lean_coupon(coupon) for coupon in order.get("coupons", [])])
    return (
        "{ items := "
        + items
        + ", coupons := "
        + coupons
        + ", regionId := "
        + _lean_string(str(order.get("regionId", "")))
        + ", loyaltyPoints := "
        + _lean_int(int(order.get("loyaltyPoints", 0)))
        + " }"
    )


def _lean_saga_state(state: str) -> str:
    mapping = {
        "Idle": ".Idle",
        "Reserved": ".Reserved",
        "Authorized": ".Authorized",
        "Captured": ".Captured",
        "Settled": ".Settled",
        "Compensating": ".Compensating",
        "Compensated": ".Compensated",
        "Failed": ".Failed",
    }
    return mapping[state]


def _lean_saga_event(event: str) -> str:
    mapping = {
        "Reserve": ".Reserve",
        "Authorize": ".Authorize",
        "Capture": ".Capture",
        "Settle": ".Settle",
        "CompensateReserve": ".CompensateReserve",
        "CompensateAuthorize": ".CompensateAuthorize",
        "CompensateCapture": ".CompensateCapture",
        "Fail": ".Fail",
    }
    return mapping[event]


def _oracle_rbac_find_role(args: tuple[Any, ...]) -> dict[str, Any] | None:
    roles, name = args
    return next((role for role in roles if role["name"] == name), None)


def _oracle_rbac_has_direct_permission(args: tuple[Any, ...]) -> bool:
    role, resource, action = args
    return any(
        permission["resource"] == resource and permission["action"] == action
        for permission in role.get("permissions", [])
    )


def _oracle_rbac_can_access(args: tuple[Any, ...]) -> bool:
    roles, role_name, resource, action, *rest = args
    depth = int(rest[0]) if rest else 5
    if depth == 0:
        return False
    role = _oracle_rbac_find_role((roles, role_name))
    if role is None:
        return False
    if _oracle_rbac_has_direct_permission((role, resource, action)):
        return True
    return any(
        _oracle_rbac_can_access((roles, parent_name, resource, action, depth - 1))
        for parent_name in role.get("inherits", [])
    )


def _oracle_pricing_tax_rate_bps(args: tuple[Any, ...]) -> int:
    (region_id,) = args
    return {
        "US-CA": 875,
        "US-TX": 625,
        "US-NY": 800,
        "UK": 2000,
    }.get(region_id, 0)


def _oracle_pricing_subtotal(args: tuple[Any, ...]) -> int:
    (order,) = args
    return sum(
        int(item["unitPrice"]) * int(item["quantity"])
        for item in order.get("items", [])
    )


def _oracle_pricing_coupon_discount(args: tuple[Any, ...]) -> int:
    (order,) = args
    subtotal = _oracle_pricing_subtotal((order,))
    raw_discount = sum(
        (subtotal * int(coupon["discountPercent"])) // 100
        for coupon in order.get("coupons", [])
    )
    return min(raw_discount, subtotal // 2)


def _oracle_pricing_loyalty_discount(args: tuple[Any, ...]) -> int:
    (order,) = args
    subtotal = _oracle_pricing_subtotal((order,))
    return min(int(order.get("loyaltyPoints", 0)), subtotal // 10)


def _oracle_pricing_final_price(args: tuple[Any, ...]) -> int:
    (order,) = args
    subtotal = _oracle_pricing_subtotal((order,))
    total_discount = _oracle_pricing_coupon_discount(
        (order,)
    ) + _oracle_pricing_loyalty_discount((order,))
    after_discount = subtotal - total_discount
    tax = (
        after_discount * _oracle_pricing_tax_rate_bps((order.get("regionId", ""),))
    ) // 10000
    return after_discount + tax


def _oracle_saga_transition(args: tuple[Any, ...]) -> str:
    state, event = args
    if event == "Fail":
        return "Failed"
    transitions = {
        ("Idle", "Reserve"): "Reserved",
        ("Reserved", "Authorize"): "Authorized",
        ("Authorized", "Capture"): "Captured",
        ("Captured", "Settle"): "Settled",
        ("Reserved", "CompensateReserve"): "Compensated",
        ("Authorized", "CompensateAuthorize"): "Compensating",
        ("Compensating", "CompensateReserve"): "Compensated",
        ("Captured", "CompensateCapture"): "Compensating",
    }
    return transitions.get((state, event), state)


def _oracle_saga_run(args: tuple[Any, ...]) -> str:
    (events,) = args
    state = "Idle"
    for event in events:
        state = _oracle_saga_transition((state, event))
    return state


def _oracle_saga_is_charged(args: tuple[Any, ...]) -> bool:
    (state,) = args
    return state in {"Captured", "Settled"}


def _lean_value_rbac_find_role(value: Any) -> str:
    return _lean_option_role(value)


def _lean_value_rbac_bool(value: Any) -> str:
    return _lean_bool(bool(value))


def _lean_value_pricing_number(value: Any) -> str:
    return _lean_int(int(value))


def _lean_value_saga_state(value: Any) -> str:
    return _lean_saga_state(str(value))


def _lean_value_saga_bool(value: Any) -> str:
    return _lean_bool(bool(value))


def _lean_call_rbac_find_role(args: tuple[Any, ...]) -> str:
    roles, name = args
    return f"_root_.findRole {_lean_role_list(roles)} {_lean_string(str(name))}"


def _lean_call_rbac_has_direct_permission(args: tuple[Any, ...]) -> str:
    role, resource, action = args
    return (
        f"_root_.hasDirectPermission {_lean_role(role)} "
        f"{_lean_string(str(resource))} {_lean_string(str(action))}"
    )


def _lean_call_rbac_can_access(args: tuple[Any, ...]) -> str:
    roles, role_name, resource, action, *rest = args
    depth = int(rest[0]) if rest else 5
    return (
        f"_root_.canAccess {_lean_role_list(roles)} "
        f"{_lean_string(str(role_name))} {_lean_string(str(resource))} "
        f"{_lean_string(str(action))} {_lean_int(depth)}"
    )


def _lean_call_pricing_subtotal(args: tuple[Any, ...]) -> str:
    (order,) = args
    return f"_root_.subtotal {_lean_order(order)}"


def _lean_call_pricing_tax_rate_bps(args: tuple[Any, ...]) -> str:
    (region_id,) = args
    return f"_root_.taxRateBps {_lean_string(str(region_id))}"


def _lean_call_pricing_coupon_discount(args: tuple[Any, ...]) -> str:
    (order,) = args
    return f"_root_.couponDiscount {_lean_order(order)}"


def _lean_call_pricing_loyalty_discount(args: tuple[Any, ...]) -> str:
    (order,) = args
    return f"_root_.loyaltyDiscount {_lean_order(order)}"


def _lean_call_pricing_final_price(args: tuple[Any, ...]) -> str:
    (order,) = args
    return f"_root_.finalPrice {_lean_order(order)}"


def _lean_call_saga_transition(args: tuple[Any, ...]) -> str:
    state, event = args
    return f"_root_.transition {_lean_saga_state(str(state))} {_lean_saga_event(str(event))}"


def _lean_call_saga_run(args: tuple[Any, ...]) -> str:
    (events,) = args
    return f"_root_.runSaga {_lean_list([_lean_saga_event(str(event)) for event in events])}"


def _lean_call_saga_is_charged(args: tuple[Any, ...]) -> str:
    (state,) = args
    return f"_root_.isCharged {_lean_saga_state(str(state))}"


FUNCTION_SEMANTICS: dict[tuple[str, str], FunctionSemantics] = {
    ("rbac_auth", "findRole"): FunctionSemantics(
        oracle=_oracle_rbac_find_role,
        lean_value=_lean_value_rbac_find_role,
        lean_call=_lean_call_rbac_find_role,
    ),
    ("rbac_auth", "hasDirectPermission"): FunctionSemantics(
        oracle=_oracle_rbac_has_direct_permission,
        lean_value=_lean_value_rbac_bool,
        lean_call=_lean_call_rbac_has_direct_permission,
    ),
    ("rbac_auth", "canAccess"): FunctionSemantics(
        oracle=_oracle_rbac_can_access,
        lean_value=_lean_value_rbac_bool,
        lean_call=_lean_call_rbac_can_access,
    ),
    ("pricing_engine", "subtotal"): FunctionSemantics(
        oracle=_oracle_pricing_subtotal,
        lean_value=_lean_value_pricing_number,
        lean_call=_lean_call_pricing_subtotal,
    ),
    ("pricing_engine", "taxRateBps"): FunctionSemantics(
        oracle=_oracle_pricing_tax_rate_bps,
        lean_value=_lean_value_pricing_number,
        lean_call=_lean_call_pricing_tax_rate_bps,
    ),
    ("pricing_engine", "couponDiscount"): FunctionSemantics(
        oracle=_oracle_pricing_coupon_discount,
        lean_value=_lean_value_pricing_number,
        lean_call=_lean_call_pricing_coupon_discount,
    ),
    ("pricing_engine", "loyaltyDiscount"): FunctionSemantics(
        oracle=_oracle_pricing_loyalty_discount,
        lean_value=_lean_value_pricing_number,
        lean_call=_lean_call_pricing_loyalty_discount,
    ),
    ("pricing_engine", "finalPrice"): FunctionSemantics(
        oracle=_oracle_pricing_final_price,
        lean_value=_lean_value_pricing_number,
        lean_call=_lean_call_pricing_final_price,
    ),
    ("payment_saga", "transition"): FunctionSemantics(
        oracle=_oracle_saga_transition,
        lean_value=_lean_value_saga_state,
        lean_call=_lean_call_saga_transition,
    ),
    ("payment_saga", "runSaga"): FunctionSemantics(
        oracle=_oracle_saga_run,
        lean_value=_lean_value_saga_state,
        lean_call=_lean_call_saga_run,
    ),
    ("payment_saga", "isCharged"): FunctionSemantics(
        oracle=_oracle_saga_is_charged,
        lean_value=_lean_value_saga_bool,
        lean_call=_lean_call_saga_is_charged,
    ),
}


def get_function_semantics(task_id: str, function_name: str) -> FunctionSemantics:
    try:
        return FUNCTION_SEMANTICS[(task_id, function_name)]
    except KeyError as error:
        available = ", ".join(
            f"{current_task}.{current_function}"
            for current_task, current_function in sorted(FUNCTION_SEMANTICS)
        )
        raise ValueError(
            f"No verification semantics available for {task_id}.{function_name}. "
            f"Available: {available}"
        ) from error


def oracle_result(task_id: str, function_name: str, args: tuple[Any, ...]) -> Any:
    return get_function_semantics(task_id, function_name).oracle(args)


def lean_value(task_id: str, function_name: str, value: Any) -> str:
    return get_function_semantics(task_id, function_name).lean_value(value)


def lean_call(task_id: str, function_name: str, args: tuple[Any, ...]) -> str:
    return get_function_semantics(task_id, function_name).lean_call(args)


__all__ = [
    "FunctionSemantics",
    "FUNCTION_SEMANTICS",
    "get_function_semantics",
    "lean_call",
    "lean_value",
    "oracle_result",
]
