from __future__ import annotations

import shutil
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path

from .interface import LeanBackend, LeanResult

_CARGO_TOML = textwrap.dedent(
    """
    [package]
    name = "candidate"
    version = "0.1.0"
    edition = "2021"

    [dependencies]
    serde = { version = "1", features = ["derive"] }
    serde_json = "1"
    """
).strip()


def _write_rust_crate(tmp: str, code: str) -> None:
    root = Path(tmp)
    (root / "Cargo.toml").write_text(_CARGO_TOML)
    src = root / "src"
    src.mkdir(exist_ok=True)
    (src / "lib.rs").write_text(code)


def _run_charon(tmp: str, timeout: int = 60) -> Path | None:
    charon = shutil.which("charon")
    if charon is None:
        return None
    try:
        proc = subprocess.run(
            [charon, "cargo", "--preset=aeneas"],
            cwd=tmp,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            return None
        llbc_files = list(Path(tmp).glob("*.llbc"))
        return llbc_files[0] if llbc_files else None
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None


def _run_aeneas(llbc: Path, timeout: int = 60) -> str | None:
    aeneas = shutil.which("aeneas")
    if aeneas is None:
        # Fall back to nix if available
        nix = shutil.which("nix")
        if nix is None:
            return None
        cmd = [nix, "run", "github:AeneasVerif/aeneas", "--", "-backend", "lean", str(llbc)]
    else:
        cmd = [aeneas, "-backend", "lean", str(llbc)]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            return None
        # Aeneas writes <llbc_stem>.lean next to the llbc file
        lean_out = llbc.with_suffix(".lean")
        if lean_out.exists():
            return lean_out.read_text()
        # Fallback: stdout may contain the generated Lean code
        return proc.stdout.strip() or None
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None


class AeneasBackend(LeanBackend):
    """Verification backend that auto-translates Rust → Lean via charon + aeneas.

    Activated by LEAN_BACKEND=aeneas.  Requires:
      - charon in PATH  (or skipped)
      - aeneas in PATH  (or nix in PATH as fallback)

    Verifies submitted Rust code against the *SpecAeneas module for the task.
    Falls back to a clear error when the toolchain is unavailable.
    """

    def verify(
        self,
        spec_module: str,
        function_name: str,
        code: str,
        symbol_name: str | None = None,
        extra_imports: list[str] | None = None,
        sample_checks: list[str] | None = None,
    ) -> LeanResult:
        from .stdin_backend import StdinBackend

        start = time.monotonic()

        with tempfile.TemporaryDirectory() as tmp:
            _write_rust_crate(tmp, code)

            llbc = _run_charon(tmp)
            if llbc is None:
                elapsed = int((time.monotonic() - start) * 1000)
                return LeanResult(
                    passed=False,
                    error=(
                        "Aeneas backend: charon failed or not found in PATH. "
                        "Install charon (https://github.com/AeneasVerif/charon) "
                        "or set LEAN_BACKEND=stdin."
                    ),
                    latency_ms=elapsed,
                    raw_stderr="",
                )

            lean_defs = _run_aeneas(llbc)
            if lean_defs is None:
                elapsed = int((time.monotonic() - start) * 1000)
                return LeanResult(
                    passed=False,
                    error=(
                        "Aeneas backend: aeneas translation failed or not found in PATH. "
                        "Install aeneas (https://github.com/AeneasVerif/aeneas) "
                        "or use `nix run github:AeneasVerif/aeneas`."
                    ),
                    latency_ms=elapsed,
                    raw_stderr="",
                )

        # Verify generated Lean definitions against the Aeneas-compatible spec
        aeneas_module = spec_module if spec_module.endswith("Aeneas") else spec_module + "Aeneas"
        return StdinBackend().verify(
            aeneas_module,
            function_name,
            lean_defs,
            symbol_name=symbol_name,
            extra_imports=extra_imports,
            sample_checks=sample_checks,
        )

    def verify_proof(self, spec_module: str, proof_code: str) -> LeanResult:
        from .stdin_backend import StdinBackend

        aeneas_module = spec_module if spec_module.endswith("Aeneas") else spec_module + "Aeneas"
        return StdinBackend().verify_proof(aeneas_module, proof_code)
