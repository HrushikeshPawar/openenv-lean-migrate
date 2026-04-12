-- File: lean/LruSpecAeneas.lean
-- LRU Cache — Aeneas-compatible specification.
-- Types mirror what Aeneas generates from Vec<(u64,u64)> Rust code.
-- Requires: lake update  (fetches the Aeneas package)

import Aeneas
open Aeneas.Primitives

namespace LruSpecAeneas

-- Aeneas maps Rust Vec<(u64, u64)> to Vec (U64 × U64)
abbrev CacheState := Vec (U64 × U64)

-- Helper: find a key in the cache (linear scan)
def findKey (cache : CacheState) (key : U64) : Option (U64 × U64) :=
  cache.val.find? (fun p => p.1 == key)

-- Trim cache to capacity (keep MRU head, drop LRU tail)
-- Returns Err if cap > Usize.max (impossible in practice)
def lruEvict (cache : CacheState) (cap : U64) : Result CacheState :=
  let trimmed := cache.val.toList.take cap.val.toNat
  let arr := trimmed.toArray
  if h : arr.size ≤ Usize.max.val then
    .ok ⟨arr, h⟩
  else
    .fail .panic

-- Insert/update key-val at MRU position; evict LRU tail if over capacity
def lruPut (cache : CacheState) (cap : U64) (key val : U64) : Result CacheState :=
  let filtered := cache.val.toList.filter (fun p => p.1 != key)
  let newList  := (key, val) :: filtered
  let trimmed  := newList.take cap.val.toNat
  let arr      := trimmed.toArray
  if h : arr.size ≤ Usize.max.val then
    .ok ⟨arr, h⟩
  else
    .fail .panic

-- Look up key; move to front on hit
def lruGet (cache : CacheState) (key : U64) : Result (Option U64 × CacheState) :=
  match findKey cache key with
  | none => .ok (none, cache)
  | some (_, v) =>
    let filtered := cache.val.toList.filter (fun p => p.1 != key)
    let newList  := (key, v) :: filtered
    let arr      := newList.toArray
    if h : arr.size ≤ Usize.max.val then
      .ok (some v, ⟨arr, h⟩)
    else
      .fail .panic

-- lruPut never exceeds capacity
theorem lruPut_bounded (cache : CacheState) (cap key val : U64) :
    ∃ c, lruPut cache cap key val = .ok c ∧ c.val.size ≤ cap.val.toNat := by
  simp only [lruPut]
  split
  · rename_i h
    exact ⟨⟨_, h⟩, rfl, by
      simp only [Array.size_toArray]
      exact List.length_take_le _ _⟩
  · simp [List.length_take_le]

end LruSpecAeneas
