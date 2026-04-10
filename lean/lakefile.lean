import Lake
open Lake DSL

package «leanmigrate»

-- No external dependencies beyond core Lean 4
-- Keeping it lean (pun intended) avoids lake-manifest complexity

lean_lib «AuthSpec» where
  srcDir := "."

lean_lib «PricingSpec» where
  srcDir := "."

lean_lib «SagaSpec» where
  srcDir := "."
