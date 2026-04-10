from __future__ import annotations

from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from lean_migrate.env.tasks import list_tasks
from lean_migrate.env.tasks import get_task
from lean_migrate.env.target_snippets import TASK_TARGET_SNIPPETS

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "scripts" / "export_lean_business_logic.py"


@lru_cache(maxsize=1)
def _load_script_module():
    spec = spec_from_file_location("export_lean_business_logic", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _build_full_submission(task_id: str) -> str:
    task = get_task(task_id)
    snippets = TASK_TARGET_SNIPPETS[task_id]
    return "\n\n".join(
        snippets[function_name]
        for function_name in task.topo_order
        if function_name in snippets
        and not task.get_function(function_name).is_proof_required
    )


def test_exporter_includes_lean_comments() -> None:
    module = _load_script_module()
    source_code = _build_full_submission("pricing_engine")
    task = get_task("pricing_engine")
    function_spec = task.get_function("finalPrice")
    assert function_spec is not None

    output = module.export_lean_business_logic(
        task_id="pricing_engine",
        function_name="finalPrice",
        source_code=source_code,
    )

    assert function_spec.lean_fragment.strip().splitlines()[0] in output
    assert "-- Lean turns one runtime sample into a concrete theorem." in output
    assert "def finalPrice" in output


def test_exporter_defaults_to_bundled_source() -> None:
    module = _load_script_module()
    task = get_task("rbac_auth")
    function_spec = task.get_function("canAccess")
    assert function_spec is not None

    output = module.export_lean_business_logic(
        task_id="rbac_auth",
        function_name="canAccess",
    )

    assert function_spec.lean_fragment.strip().splitlines()[0] in output
    assert "def canAccess" in output


def test_exporter_can_emit_proof_fragment() -> None:
    module = _load_script_module()

    output = module.export_lean_business_logic(
        task_id="payment_saga",
        function_name="no_double_charge_proof",
        source_code="",
        include_proof=True,
    )

    assert "proof obligation" in output
    assert "theorem no_double_charge" in output


def test_exporter_task_ids_follow_registry() -> None:
    module = _load_script_module()

    assert module.TASK_IDS == tuple(task_info["task_id"] for task_info in list_tasks())
