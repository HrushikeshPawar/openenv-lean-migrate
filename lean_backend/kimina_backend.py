"""KiminaBackend: remote Lean verification via the Kimina HTTP service.

Sends generated Lean code to a running Kimina server (default localhost:12332).
Select this backend with the environment variable LEAN_BACKEND=kimina.
Falls back gracefully with a clear error message when the server is unreachable.

get_backend() is the factory used by EpisodeState and inference.py to pick
the active backend from LEAN_BACKEND (stdin | kimina | aeneas).
"""

from __future__ import annotations

import os
import textwrap
import time

import httpx

from .interface import LeanBackend, LeanResult

KIMINA_URL = os.environ.get("KIMINA_URL", "http://localhost:12332")


class KiminaBackend(LeanBackend):
    def _call_kimina(self, code: str) -> LeanResult:
        start_time = time.monotonic()
        try:
            with httpx.Client(timeout=20.0) as client:
                response = client.post(f"{KIMINA_URL}/verify", json={"code": code})
                response.raise_for_status()
                payload = response.json()

            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            passed = payload.get("status") == "success"
            stderr = payload.get("stderr", "")
            stdout = payload.get("stdout", "")
            return LeanResult(
                passed=passed,
                error="" if passed else (stderr.strip() or stdout.strip()),
                latency_ms=payload.get("elapsed_ms", elapsed_ms),
                raw_stderr=stderr,
            )
        except httpx.ConnectError:
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            return LeanResult(
                passed=False,
                error=f"Kimina server not running at {KIMINA_URL}.",
                latency_ms=elapsed_ms,
                raw_stderr="",
            )
        except Exception as error:
            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            return LeanResult(
                passed=False,
                error=f"Kimina backend error: {error}",
                latency_ms=elapsed_ms,
                raw_stderr="",
            )

    def verify(
        self,
        spec_module: str,
        function_name: str,
        code: str,
        symbol_name: str | None = None,
        extra_imports: list[str] | None = None,
        sample_checks: list[str] | None = None,
    ) -> LeanResult:
        module_name = f"lean.{spec_module}" if not spec_module.startswith("lean.") else spec_module
        import_lines = [f"import {module_name}"]
        for module_name in extra_imports or []:
            prefixed_name = (
                module_name
                if module_name.startswith("lean.")
                else f"lean.{module_name}"
            )
            import_lines.append(f"import {prefixed_name}")

        sections = [
            "\n".join(import_lines),
            code,
        ]
        if sample_checks:
            sections.extend(sample_checks)
        sections.append(f"#check {symbol_name or f'_root_.{function_name}'}")
        lean_code = "\n\n".join(section for section in sections if section.strip())
        return self._call_kimina(lean_code)

    def verify_proof(self, spec_module: str, proof_code: str) -> LeanResult:
        if "sorry" in proof_code:
            return LeanResult(
                passed=False,
                error="Proof contains 'sorry'.",
                latency_ms=0,
                raw_stderr="",
            )

        lean_code = textwrap.dedent(
            f"""
            import lean.{spec_module}
            open {spec_module}

            {proof_code}
            """
        ).strip()
        return self._call_kimina(lean_code)


def get_backend() -> LeanBackend:
    backend_name = os.environ.get("LEAN_BACKEND", "stdin").lower()
    if backend_name == "kimina":
        return KiminaBackend()
    if backend_name == "aeneas":
        from .aeneas_backend import AeneasBackend
        return AeneasBackend()
    from .stdin_backend import StdinBackend
    return StdinBackend()