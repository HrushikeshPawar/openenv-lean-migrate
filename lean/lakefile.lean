import Lake
open Lake DSL

package «leanmigrate»

-- NOTE: Aeneas integration is NOT compiled in the main build.
-- Reason: Aeneas Lean backend targets a different toolchain (v4.28.0-rc1)
--         than this project (v4.29.0), and requires mathlib as an extra dep.
--
-- To compile *SpecAeneas files manually:
--   1. Create a separate Lake project targeting leanprover/lean4:v4.28.0-rc1
--   2. Add: require Aeneas from git
--             "https://github.com/AeneasVerif/aeneas" @ "main" with {
--               subDir := "backends/lean"
--             }
--   3. Copy the *SpecAeneas.lean files into that project.
--
-- The LEAN_BACKEND=aeneas Python backend (lean_backend/aeneas_backend.py)
-- works independently: it calls charon + aeneas CLI to translate Rust → Lean
-- and then feeds the output to StdinBackend for verification.

lean_lib «AuthSpec» where
  srcDir := "."

lean_lib «PricingSpec» where
  srcDir := "."

lean_lib «SagaSpec» where
  srcDir := "."

lean_lib «PathSpec» where
  srcDir := "."

lean_lib «ExprSpec» where
  srcDir := "."

lean_lib «LruSpec» where
  srcDir := "."

lean_lib «ShortestPathSpec» where
  srcDir := "."

lean_lib «IntervalSpec» where
  srcDir := "."

-- *SpecAeneas libraries are NOT listed here — see comment above.
-- They live in lean/*SpecAeneas.lean as interface documentation.
