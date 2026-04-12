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
    "path_canonicalizer": {
        "normalizePath": """
pub fn normalize_path(path: Vec<String>) -> Vec<String> {
    let mut acc: Vec<String> = Vec::new();
    for seg in path {
        match seg.as_str() {
            "." => {}
            ".." => { acc.pop(); }
            _ => acc.push(seg),
        }
    }
    acc
}
""".strip(),
        "joinPaths": """
pub fn join_paths(base: Vec<String>, rel: Vec<String>) -> Vec<String> {
    let mut combined = base;
    combined.extend(rel);
    normalize_path(combined)
}
""".strip(),
        "pathDepth": """
pub fn path_depth(path: Vec<String>) -> usize {
    path.len()
}
""".strip(),
    },
    "expression_eval": {
        "evalBinOp": """
pub fn eval_bin_op(op: &str, a: i64, b: i64) -> Option<i64> {
    match op {
        "Add" => Some(a + b),
        "Sub" => Some(a - b),
        "Mul" => Some(a * b),
        "Div" => if b == 0 { None } else { Some(a / b) },
        _ => None,
    }
}
""".strip(),
        "evalExpr": """
pub fn eval_expr(expr: &serde_json::Value) -> Option<i64> {
    let tag = expr["tag"].as_str()?;
    match tag {
        "Lit" => Some(expr["n"].as_i64()?),
        "BinOp" => {
            let op = expr["op"].as_str()?;
            let lv = eval_expr(&expr["l"])?;
            let rv = eval_expr(&expr["r"])?;
            eval_bin_op(op, lv, rv)
        }
        _ => None,
    }
}
""".strip(),
    },
    "lru_cache": {
        "lruEvict": """
pub fn lru_evict(cache: Vec<(u64, u64)>, cap: usize) -> Vec<(u64, u64)> {
    cache.into_iter().take(cap).collect()
}
""".strip(),
        "lruPut": """
pub fn lru_put(cache: Vec<(u64, u64)>, cap: usize, key: u64, val: u64) -> Vec<(u64, u64)> {
    let filtered: Vec<(u64, u64)> = cache.into_iter().filter(|p| p.0 != key).collect();
    let mut result = vec![(key, val)];
    result.extend(filtered);
    result.into_iter().take(cap).collect()
}
""".strip(),
        "lruGet": """
pub fn lru_get(cache: Vec<(u64, u64)>, key: u64) -> (Option<u64>, Vec<(u64, u64)>) {
    let found = cache.iter().find(|p| p.0 == key).map(|&(_, v)| v);
    match found {
        None => (None, cache),
        Some(v) => {
            let new_cache: Vec<(u64, u64)> = std::iter::once((key, v))
                .chain(cache.into_iter().filter(|p| p.0 != key))
                .collect();
            (Some(v), new_cache)
        }
    }
}
""".strip(),
    },
    "shortest_path": {
        "dijkstra": """
use std::collections::BinaryHeap;
use std::cmp::Reverse;

pub fn dijkstra(edges: Vec<(u64, u64, u64)>, n: usize, src: usize) -> Vec<Option<u64>> {
    let mut dist: Vec<Option<u64>> = vec![None; n];
    if src >= n {
        return dist;
    }
    dist[src] = Some(0);
    let mut heap: BinaryHeap<Reverse<(u64, usize)>> = BinaryHeap::new();
    heap.push(Reverse((0, src)));
    while let Some(Reverse((d, u))) = heap.pop() {
        if dist[u].map_or(true, |existing| d > existing) {
            continue;
        }
        for &(fr, to, w) in &edges {
            let fr = fr as usize;
            let to = to as usize;
            if fr == u && to < n {
                let nd = d + w;
                if dist[to].map_or(true, |existing| nd < existing) {
                    dist[to] = Some(nd);
                    heap.push(Reverse((nd, to)));
                }
            }
        }
    }
    dist
}
""".strip(),
        "shortestDist": """
pub fn shortest_dist(edges: Vec<(u64, u64, u64)>, n: usize, src: usize, dst: usize) -> Option<u64> {
    dijkstra(edges, n, src).get(dst).copied().flatten()
}
""".strip(),
    },
    "interval_scheduler": {
        "mergeIntervals": """
pub fn merge_intervals(mut intervals: Vec<(i64, i64)>) -> Vec<(i64, i64)> {
    if intervals.is_empty() {
        return vec![];
    }
    intervals.sort_by_key(|&(s, e)| (s, e));
    let mut result: Vec<(i64, i64)> = vec![intervals[0]];
    for &(s, e) in &intervals[1..] {
        let last = result.last_mut().unwrap();
        if s <= last.1 {
            last.1 = last.1.max(e);
        } else {
            result.push((s, e));
        }
    }
    result
}
""".strip(),
        "maxSchedule": """
pub fn max_schedule(mut intervals: Vec<(i64, i64)>) -> Vec<(i64, i64)> {
    if intervals.is_empty() {
        return vec![];
    }
    intervals.sort_by_key(|&(s, e)| (e, s));
    let mut result: Vec<(i64, i64)> = Vec::new();
    let mut last_end: Option<i64> = None;
    for &(s, e) in &intervals {
        if last_end.map_or(true, |le| s >= le) {
            result.push((s, e));
            last_end = Some(e);
        }
    }
    result
}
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
