# Test Harness Templates Reference

Detailed templates for generating minimal, deterministic reproducers per hazard
type. Referenced from Phase 4 of the main SKILL.md.

## Harness Design Principles

1. **Minimal**: Strip everything not needed to trigger the hazard. The harness
   should be < 50 lines if possible.
2. **Deterministic failure**: Use latches, barriers, or sleep-based sequencing
   to force the dangerous interleaving. Don't rely on "run it 1000 times and
   hope." Nondeterministic tests are worse than no tests.
3. **Assertion on the broken invariant**: The test should assert on the thing
   that goes wrong (corrupted data, deadlock detected, resource leak counted),
   not just "it didn't crash."
4. **Comment the interleaving**: Annotate the harness with the exact sequence
   of events that triggers the hazard, keyed to the hazard ID.

---

## H1 (TOCTOU) — Force interleaving between check and use

```
Template structure:
  1. Actor A performs the CHECK on shared resource
  2. Barrier/signal: ensure Actor B runs next
  3. Actor B MUTATES the shared resource
  4. Barrier/signal: ensure Actor A runs next
  5. Actor A performs the USE — assert it fails or produces wrong result
```

Language hint: In Python, use `threading.Event`. In Go, use channels.
In Java, use `CountDownLatch`. In JS, stagger with `setTimeout(0)` or
`queueMicrotask` in specific order.

---

## H2 / H12 (Deadlock / Lock Graph Cycle) — Force lock ordering collision

```
Template structure:
  1. Actor A acquires Lock X, then signals ready
  2. Actor B acquires Lock Y, then signals ready
  3. Both actors try to acquire the other lock
  4. Detect deadlock via timeout (e.g., tryLock with 1s timeout)
  5. Assert: at least one actor timed out = deadlock confirmed
```

Important: Use `tryLock` with a timeout rather than blocking forever —
otherwise the test itself hangs.

---

## H3 (Unguarded Shared Mutation) — Data corruption under contention

```
Template structure:
  1. Initialize shared counter/data to known value
  2. Spawn N actors, each performing M increments/mutations
  3. Join all actors
  4. Assert: final value == expected (N * M + initial)
  5. If assert fails, shared mutation was not atomic
```

This is the simplest and most reliable harness. Run with N=10, M=10000
for near-certain failure on unprotected state.

---

## H4 (Missing Error State) — Trigger the missing path

```
Template structure:
  1. Mock/stub the external dependency to ALWAYS fail
  2. Trigger the transition that depends on it
  3. Assert: system reaches a defined error state (not stuck, not crashed,
     not silently continuing)
  4. If no error state exists, the system hangs or produces corrupt output
```

---

## H7 (Stale State / Cache Incoherence) — Mutate source, check cache

```
Template structure:
  1. Read value via cache → record cached_value
  2. Mutate source of truth directly (bypass cache)
  3. Read value via cache again → record new_cached_value
  4. Assert: new_cached_value reflects the mutation (if cache should be
     coherent) OR document that staleness is expected + bounded
```

---

## H8 (Non-Atomic Composite) — Fail mid-transaction

```
Template structure:
  1. Begin the composite operation (e.g., debit + credit)
  2. Inject failure after step 1 but before step 2 (mock, kill, exception)
  3. Assert: system is in a consistent state (either both happened or
     neither happened)
  4. If step 1 committed but step 2 didn't → invariant violated
```

---

## H10 (Zombie State / Resource Leak) — Kill the actor, check cleanup

```
Template structure:
  1. Open resource, enter "active" state
  2. Simulate ungraceful disconnect (kill actor, drop connection, timeout)
  3. Wait for cleanup timeout + buffer
  4. Assert: resource was released (connection count == 0, file handle
     closed, memory freed)
```

---

## H11 (Priority Inversion) — Starve the high-priority actor

```
Template structure:
  1. Low-priority actor acquires shared lock
  2. High-priority actor attempts to acquire same lock → blocks
  3. Medium-priority actors flood the scheduler with CPU work
  4. Measure time until high-priority actor gets the lock
  5. Assert: time > threshold = priority inversion occurring
```

Note: This harness only works in environments with real priority scheduling
(RTOS, Linux RT, thread priorities). In cooperative/event-loop environments,
adapt to measure queue starvation instead.

---

## Harness Output Format

For each hazard, produce:

```
### Test Harness: H[N] — [Hazard Name]
**File:** test_h[n]_[short_description].[ext]
**Confidence that this reproduces the bug:** [score]
**Expected behavior (without fix):** [what the test shows]
**Expected behavior (with fix):** [what the test should show after fix]
**How to run:** [single command]
```
