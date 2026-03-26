---
name: state-machine-analyzer
description: >
  Analyze code and systems as state machines to find concurrency bugs, race conditions,
  deadlocks, state leaks, and dangerous transitions. This skill has TWO activation modes:

  MODE 1 — AUTO-TRIGGER (Passive Sentinel): This skill activates AUTOMATICALLY whenever
  code containing concurrency primitives is shared, uploaded, or discussed — even if the
  user did NOT ask for a concurrency review. Scan for: threading/multiprocessing imports,
  async/await with shared state, mutexes, locks, channels, goroutines, synchronized blocks,
  atomic operations, database transactions with FOR UPDATE, message queue consumers, worker
  pools, or distributed lock patterns. If detected, run a lightweight hazard scan silently
  and respond using the graduated response model (see references/auto-trigger.md): Level 0
  = silence (no hazards), Level 1 = shoulder tap (brief mention), Level 2 = flag (callout
  block), Level 3 = full report (critical findings). IMPORTANT: Always read
  references/auto-trigger.md before auto-triggering to follow the anti-annoyance rules.

  MODE 2 — EXPLICIT INVOCATION: Triggered when the user explicitly mentions: "race condition",
  "deadlock", "concurrency bug", "state machine", "state explosion", "model the states",
  "check for race conditions", "state transitions", "thread safety", "async bugs", "locking
  issues", "shared state", "TOCTOU", "priority inversion", "lock graph", or asks to
  "visualize the states", "find state bugs", "is this thread-safe", "what happens if two
  requests hit this at the same time", "fix the concurrency bugs". In this mode, run the
  full analysis (Phases 1-5).

  AUTO-TRIGGER IS THE DEFAULT. If the user shares code with threads, locks, async, or
  distributed patterns, this skill should activate even if they asked something unrelated
  like "refactor this" or "add a feature to this". The concurrency review happens in
  addition to whatever they asked for. Read references/auto-trigger.md for graduated
  response rules so you don't overwhelm the user.
---

# State Machine Analyzer

A Turing-inspired skill that models programs as state machines and identifies
dangerous state transitions — race conditions, deadlocks, resource leaks,
phantom states, priority inversion, and state explosion risks.

## Core Philosophy

> "A Turing machine is defined by its states and transitions.
> So is every bug in your concurrent system."

This skill treats code not as text but as a **formal state system**. The goal
is not just to find syntax errors, but to reason about what states the program
can reach, which transitions are unguarded, and where the state space becomes
dangerous.

## Dual-Mode Operation

This skill operates in two modes:

**Passive Sentinel (Auto-Trigger):** Activates automatically when code with
concurrency primitives is detected. Runs a lightweight scan and responds with
graduated severity — from silence (no issues) to a shoulder tap (minor concern)
to a full report (critical hazard). **Read `references/auto-trigger.md` before
auto-triggering** — it contains the signal detection catalog, graduated response
levels, scan depth rules, and anti-annoyance rules.

**Full Analysis (Explicit Invocation):** When the developer explicitly asks
for concurrency review, run the complete Phase 1-5 pipeline below.

## Reference Files

- `references/auto-trigger.md` — Signal detection catalog, graduated response
  model, anti-annoyance rules, configuration hooks. **READ THIS FIRST when
  auto-triggering.**
- `references/harness-templates.md` — Detailed test harness templates per
  hazard type. Referenced from Phase 4.

---

## Workflow

### Phase 1: Extract the State Model

Read the code (or system description) and identify:

1. **States** — The distinct conditions the system can be in.
   - For a UI: idle, loading, error, success, stale
   - For a server: accepting, processing, waiting_on_db, responding, draining
   - For a lock: unlocked, locked_by_A, locked_by_B, contended
   - For a database row: created, updated, soft_deleted, hard_deleted

2. **Transitions** — What causes state changes.
   - Function calls, API requests, user events, timers, signals
   - Pay special attention to **implicit transitions** (timeouts, GC, OOM kills)

3. **Shared Resources** — Anything touched by more than one actor.
   - Global variables, database rows, files, caches, message queues
   - Identify the **granularity of access control** (row-level lock? table lock? no lock?)

4. **Actors** — Who/what can trigger transitions.
   - Threads, goroutines, async tasks, microservices, users, cron jobs

Output a structured model:

```
STATES: [list of states with brief descriptions]
TRANSITIONS: [from_state -> to_state : trigger / guard]
SHARED RESOURCES: [resource : accessed_by : protection_mechanism]
ACTORS: [list of concurrent actors]
```

### Phase 2: Hazard Analysis

Apply these hazard patterns against the extracted model. For each hazard found,
record: the pattern name, the specific states/transitions involved, severity
(critical / warning / info), a concrete scenario showing how it triggers,
and a confidence score (see Phase 2b).

#### Hazard Catalog

**H1 — TOCTOU (Time-of-Check-to-Time-of-Use)**
- Pattern: State is checked in one step, acted on in a later step, with no
  atomicity guarantee between them.
- Example: `if file_exists(f): open(f)` — file can be deleted between check and open.
- Look for: if-then-act patterns on shared resources without locks or atomic ops.
- Severity: CRITICAL when it involves security (auth checks), WARNING otherwise.

**H2 — Lock Ordering Violation (Deadlock Risk)**
- Pattern: Two or more actors acquire the same set of locks in different orders.
- Example: Thread A locks(X) then locks(Y); Thread B locks(Y) then locks(X).
- Look for: Nested lock acquisitions, especially across function boundaries.
- Severity: CRITICAL — deadlocks halt the system.

**H3 — Unguarded Shared Mutation**
- Pattern: A shared resource is read or written without synchronization.
- Example: Two goroutines incrementing a counter without a mutex.
- Look for: Any shared resource in the model whose protection_mechanism is "none".
- Severity: CRITICAL for writes, WARNING for reads (stale reads may be acceptable).

**H4 — Missing Error/Terminal States**
- Pattern: The state machine has transitions that can fail, but no error state
  is defined or reachable from that transition.
- Example: HTTP request can timeout, but the state machine only handles success.
- Look for: Transitions with external dependencies (network, disk, user input)
  that lack a failure edge.
- Severity: WARNING — leads to stuck states and resource leaks.

**H5 — Phantom States (Unreachable or Unhandled)**
- Pattern: A state exists in the code (e.g., an enum variant) but no transition
  leads to it, OR a state is reachable but no code handles it.
- Example: An `enum Status { Active, Suspended, Banned }` where `Banned` is
  never set anywhere, or is set but never checked.
- Look for: Enum variants / status fields with asymmetric read/write usage.
- Severity: INFO if unreachable, WARNING if reachable but unhandled.

**H6 — State Explosion**
- Pattern: N independent components each with M states produce M^N combined
  states, making exhaustive reasoning impossible.
- Example: 10 microservices each with 5 states = 9,765,625 combined states.
- Look for: Multiple independent actors with their own state that interact.
- Report: The combinatorial size AND suggest decomposition strategies
  (e.g., "these 3 services can be analyzed independently").
- Severity: WARNING — not a bug itself, but makes bugs invisible.

**H7 — Stale State / Cache Incoherence**
- Pattern: A cached or local copy of state diverges from the source of truth
  with no invalidation mechanism.
- Example: A UI component reads user permissions on mount but never refreshes
  them — user gets deactivated but UI still shows admin controls.
- Look for: Any state that is copied/cached with TTL=infinity or no subscription
  to changes.
- Severity: WARNING, escalate to CRITICAL if it's a security boundary.

**H8 — Non-Atomic Composite Transitions**
- Pattern: A transition that should be atomic is actually composed of multiple
  steps, any of which can fail independently.
- Example: "Transfer money" = debit(A) + credit(B) — if credit(B) fails after
  debit(A) succeeds, money vanishes.
- Look for: Multi-step operations on shared state without transactions or
  saga/compensation patterns.
- Severity: CRITICAL for data integrity, WARNING for non-critical state.

**H9 — Livelock / Spin**
- Pattern: Two or more actors keep changing state in response to each other,
  but no progress is made.
- Example: Two threads both back off and retry on contention, but their retry
  timers are synchronized, so they always collide.
- Look for: Retry loops on shared resources without jitter/backoff.
- Severity: WARNING.

**H10 — Zombie State / Resource Leak**
- Pattern: A state is entered but never exited, holding resources indefinitely.
- Example: A connection is opened and moved to "active" state, but if the client
  disconnects ungracefully, no transition to "closed" ever fires.
- Look for: States that hold resources (connections, file handles, memory) with
  no timeout or cleanup transition.
- Severity: CRITICAL for production systems (memory leaks, connection exhaustion).

**H11 — Priority Inversion**
- Pattern: A high-priority actor is blocked waiting on a resource held by a
  low-priority actor, while a medium-priority actor preempts the low-priority
  one — causing the high-priority actor to wait longer than the medium one.
- Classic example: Mars Pathfinder (1997). A high-priority bus task waited on a
  mutex held by a low-priority meteorological task. Medium-priority tasks
  preempted the met task, starving the bus task, triggering a watchdog reset.
- Look for:
  - Shared locks/mutexes between actors of different priorities
  - Thread pools where critical-path tasks share a pool with background tasks
  - Database connections where batch jobs hold locks needed by user-facing queries
  - Message queues where high-priority consumers are behind low-priority messages
  - Any system where "who runs next" and "who holds the resource" are governed
    by different scheduling policies
- Variants to check:
  - **Unbounded priority inversion**: No protocol exists to boost the low-priority
    holder — the high-priority actor can be blocked indefinitely.
  - **Priority inheritance missing**: The language/OS supports priority inheritance
    (e.g., `PTHREAD_PRIO_INHERIT`, RT mutexes in Linux) but the code uses
    default mutexes that don't inherit.
  - **Thread pool starvation as disguised inversion**: A fixed-size pool serves
    both critical and background work. If background tasks fill the pool, critical
    tasks queue behind them — functionally identical to priority inversion even
    without explicit priorities.
  - **Database-level inversion**: A long-running analytics query holds a row/table
    lock that blocks a latency-sensitive user transaction, while mid-priority
    cron jobs keep the DB scheduler busy.
- Severity: CRITICAL when it affects real-time or latency-sensitive paths,
  WARNING in batch/background systems.

**H12 — Lock Graph Cycle (Deadlock via Graph Analysis)**
- Pattern: Deadlock detection that goes beyond simple lock ordering (H2) by
  constructing a **lock acquisition graph** (also called a wait-for graph) and
  finding cycles. This catches deadlocks that ordering analysis misses —
  particularly those involving dynamic lock sets, conditional lock paths, and
  locks acquired across function call boundaries.
- How it works:
  1. Build a directed graph: nodes are locks/resources, edges are
     "actor A holds lock X and is waiting for lock Y" → edge from X to Y.
  2. Also build the **call-graph-aware lock set**: for each function, compute
     which locks it holds at entry and which it acquires (including via callees).
     This catches the common case where `function_a()` holds lock X and calls
     `function_b()` which acquires lock Y — the nesting isn't visible locally.
  3. A cycle in this graph = a potential deadlock.
- What this catches that H2 misses:
  - **Dynamic lock sets**: Locks chosen at runtime (e.g., locking `user[id]`
    where id varies) — two actors locking `user[1]` then `user[2]` vs
    `user[2]` then `user[1]`.
  - **Conditional lock paths**: Lock Y is only acquired inside an `if` branch
    while holding lock X — the cycle only exists on that branch.
  - **Cross-function nesting**: Lock X held in `caller()`, lock Y acquired in
    `callee()` — no single function shows both locks.
  - **Reader-writer lock interactions**: Deadlocks between read-lock and
    write-lock acquisitions on the same resource.
  - **Try-lock failures leading to retry cycles**: Actor tries lock, fails,
    retries in a pattern that creates a logical cycle.
- Output: The lock graph itself (as a Mermaid diagram) with cycles highlighted,
  plus the concrete call paths that create each cycle.
- Severity: CRITICAL — any cycle is a potential deadlock.

### Phase 2b: Confidence Scoring

After identifying hazards, assign each a **confidence score** from 0.0 to 1.0
that reflects how certain the analysis is that the hazard is real (not a false
positive). This is critical for usability — a report full of low-confidence
warnings wastes the developer's time.

#### Confidence Factors

Score each hazard by evaluating these factors. Each factor adjusts confidence
up or down. Start at 0.5 (uncertain) and adjust:

| Factor | Adjustment | Example |
|---|---|---|
| **Direct evidence in code** | +0.2 to +0.3 | Saw two threads write to same variable without lock |
| **Inferred from structure** | +0.1 | Function signatures suggest sharing, but didn't see call site |
| **Known protection exists but may be insufficient** | -0.1 | Mutex exists but scope unclear |
| **Language/runtime prevents this class of bug** | -0.3 | Rust ownership prevents H3 (unless `unsafe`) |
| **Pattern is common in this language/framework** | +0.1 | Go goroutine + shared map is a classic H3 |
| **Code is in hot path / production critical** | +0.1 | Error handler vs. main transaction path |
| **Only triggerable under high contention** | -0.1 | Race requires exact interleaving |
| **Analysis based on description, not code** | -0.2 | User described system verbally |

#### Confidence Tiers

- **0.8–1.0 (HIGH)**: Near-certain. Direct evidence in code. Fix immediately.
- **0.5–0.79 (MEDIUM)**: Likely real but depends on runtime conditions or code
  not visible in the analysis. Investigate and confirm.
- **0.2–0.49 (LOW)**: Possible but speculative. May be a false positive. Worth
  noting but don't alarm the developer.
- **0.0–0.19 (SPECULATIVE)**: Based on structural similarity only. Mention in
  an appendix, not the main report.

#### Display Format

Add to each hazard entry:

```
**Confidence:** 0.75 (MEDIUM)
**Rationale:** Direct evidence of unguarded write (+0.3), but a mutex exists
in a nearby function that *might* cover this path (-0.1). Go map access
pattern is a known hazard in this language (+0.1). Started at 0.5, adjusted
to 0.75 after deducting for possible protection.
```

Only surface hazards with confidence >= 0.2 in the main report. Anything
below 0.2 goes in an appendix section titled "Speculative / Low-Confidence
Observations."

### Phase 3: Generate Report

Produce three outputs:

#### 3a. State Diagram (Mermaid)

Generate a Mermaid `stateDiagram-v2` showing all states, transitions, and
annotations for hazards. Use these conventions:

- Normal states: default styling
- Hazardous transitions: label with `⚠️ H1`, `⚠️ H2`, etc.
- Missing error states: show as dashed lines to a `[missing_error_state]` node
- Use `note` blocks for brief hazard descriptions

Example:
```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Processing : request_received
    Processing --> Responding : query_complete
    Processing --> Error : query_failed
    Responding --> Idle : response_sent
    Error --> Idle : error_handled
    Processing --> Processing : ⚠️ H3 unguarded counter++
    note right of Processing : Shared counter modified\nwithout mutex
```

#### 3b. Hazard Report

For each hazard found, output:

```
## [SEVERITY] H[N] — [Hazard Name]  |  Confidence: [score] ([tier])

**Where:** [specific file/function/line or system component]
**States involved:** [from_state -> to_state]
**Scenario:** [concrete step-by-step showing how the bug triggers]
**Confidence rationale:** [1-2 sentences explaining the score]
**Fix:** [specific recommendation — see Phase 5 for full resolution]
**Test harness:** [reference to Phase 4 harness, or "N/A — confidence too low"]
```

#### 3c. State Space Summary

```
Total states identified: N
Total transitions: M
Shared resources: K
Hazards found: X critical, Y warning, Z info
  - HIGH confidence (>=0.8): [count]
  - MEDIUM confidence (0.5-0.79): [count]
  - LOW confidence (0.2-0.49): [count]
  - SPECULATIVE (<0.2): [count, in appendix]
State space size: [if multiple actors, compute combinatorial size]
Decomposition possible: [yes/no — can subsystems be analyzed independently?]
Lock graph cycles: [count, if H12 analysis was performed]
Priority levels detected: [list, if H11 analysis was performed]
```

---

## Language-Specific Guidance

When analyzing code, apply language-specific knowledge:

### Python
- `asyncio`: Check for unawaited coroutines, missing locks on shared state
  between tasks, `asyncio.gather` without error handling
- `threading`: Check for GIL misconceptions (GIL doesn't protect compound ops)
- `multiprocessing`: Check for shared state via `Value`/`Array` without locks

### Go
- Goroutines: Check for shared state without channels or mutexes
- Channels: Check for unbuffered channel deadlocks, closed channel panics
- `sync.WaitGroup`: Check for Add/Done mismatches
- Context cancellation: Check for leaked goroutines when context is cancelled

### JavaScript/TypeScript
- Event loop: Check for race conditions in async/await sequences
- React: Check for stale closures over state, missing dependency arrays
- Node.js: Check for callback-based code with shared mutable state

### Java
- `synchronized`: Check for lock ordering, monitor scope
- `ConcurrentHashMap`: Check for compound check-then-act patterns
- `volatile`: Check for visibility vs atomicity confusion
- `ExecutorService`: Check for unhandled `Future` exceptions

### Rust
- Ownership model prevents many hazards — focus on `unsafe` blocks,
  `Arc<Mutex<T>>` patterns, and async runtimes (tokio)
- Check for deadlocks in `Mutex` nesting even though data races are prevented

### Distributed Systems
- Check for: split-brain, network partitions, eventual consistency violations
- Check saga patterns for missing compensating transactions
- Check distributed locks for fencing token usage

---

## When the Input Is a Description (Not Code)

Sometimes the user will describe a system rather than provide code:
"I have a service that reads from a queue and writes to a database..."

In this case:
1. Ask clarifying questions about actors, shared resources, and failure modes
2. Build the state model from the description
3. Run the same hazard analysis
4. Caveat findings: "Based on the description, these are potential hazards —
   the actual code may have protections not mentioned."

---

## Interaction with Other Tools

- **Mermaid diagrams**: Use the Figma `generate_diagram` tool if connected for
  state diagrams, otherwise use the Visualizer
- **Code execution**: If the user provides runnable code, consider writing a
  small test harness that demonstrates the race condition / deadlock
- **File output**: For large reports, write to a markdown file and present it

---

## Example Trigger Phrases and Expected Behavior

| User says / does | Mode | Skill action |
|---|---|---|
| Shares code with threads/locks/async (no explicit request) | Auto-trigger | Lightweight scan → graduated response (Level 0–3 per `references/auto-trigger.md`) |
| "Is this thread-safe?" | Explicit | Full analysis: extract model, check H1-H12, report |
| "Model the states in this service" | Explicit | Phase 1 only: extract and visualize the state model |
| "What happens if two users hit this endpoint simultaneously?" | Explicit | Focused analysis on H1, H3, H8, H11 for that endpoint |
| "Check this for deadlocks" | Explicit | Focused analysis on H2, H12 (lock graph), H9 |
| "I keep getting stale data in my React app" | Explicit | Focused analysis on H7, stale closures, + fix proposals |
| "Review this distributed system design" | Explicit | Full analysis with focus on H6, H8, H11, distributed patterns |

---

## Phase 4: Test Harness Generation

For each hazard found with confidence >= 0.5, generate a **minimal reproducer**
— a self-contained test that demonstrates the bug triggers under the right
conditions. The goal is to make the hazard *visible and believable* to the
developer, not just theoretical.

**Read `references/harness-templates.md` for detailed templates per hazard type.**

Key principles:
- **Minimal** (< 50 lines), **deterministic** (forced interleavings, not "run
  1000 times and hope"), **asserting on the broken invariant** (not just "didn't
  crash"), and **annotated** with the exact sequence of events.
- Templates exist for: H1 (TOCTOU), H2/H12 (deadlock), H3 (unguarded mutation),
  H4 (missing error state), H7 (stale cache), H8 (non-atomic composite),
  H10 (zombie/resource leak), and H11 (priority inversion).

### Harness Output Format

For each hazard, produce:

```
### Test Harness: H[N] — [Hazard Name]
**File:** test_h[n]_[short_description].[ext]
**Confidence that this reproduces the bug:** [score]
**Expected behavior (without fix):** [what the test shows]
**Expected behavior (with fix):** [what the test should show after fix]
**How to run:** [single command]
```

---

## Phase 5: Resolution

After analysis and testing, the skill should **propose fixes** for each hazard.
The resolution strategy depends on how unambiguous the fix is.

### Resolution Philosophy

Turing would remind us: **the fix depends on the system's intended semantics,
not just its structure.** An unguarded shared variable could be fixed by adding
a mutex, switching to a channel, using an atomic, making the data immutable,
or redesigning the architecture. These have different performance, complexity,
and correctness trade-offs.

Therefore, resolution operates in three tiers:

### Tier 1 — Auto-Apply (Safe, Unambiguous Fixes)

These fixes can be applied directly to the code without asking. They are
structurally correct and carry no trade-off risk.

| Hazard | Auto-fix |
|---|---|
| H4 (Missing error state) | Add error state + transition stub with TODO comment |
| H5 (Phantom state, unreachable variant) | Add compiler warning / lint annotation |
| H10 (Zombie state, missing cleanup) | Add timeout/finalizer with configurable duration |

**Rules for auto-apply:**
- The fix must not change the program's behavior on the happy path
- The fix must be additive (adding code, not restructuring)
- The fix must include a `// FIXME(state-analyzer): ...` comment explaining why
- After applying, re-run Phase 2 to verify the hazard is resolved and no new
  hazards were introduced

### Tier 2 — Propose with Ranked Alternatives

For hazards where multiple valid fixes exist, present options ranked by
trade-off profile. Let the developer choose.

Format:

```
## Fix Options for H[N] — [Hazard Name]

### Option A: [Name] — [1-line summary]
**Trade-offs:** [performance | complexity | correctness | scope of change]
**Code change:** [diff or description]
**Confidence this resolves it:** [score]
**New risks introduced:** [any new hazards this might create]

### Option B: [Name] — [1-line summary]
...

**Recommendation:** Option [X] because [reason based on the specific codebase
context — e.g., "this codebase already uses channels for other coordination,
so a channel-based fix is idiomatic here"]
```

Hazards that use Tier 2:

| Hazard | Why multiple fixes exist |
|---|---|
| H1 (TOCTOU) | Atomic CAS vs lock vs redesign to eliminate the check |
| H2 / H12 (Deadlock) | Enforce ordering vs coarsen locks vs lock-free redesign |
| H3 (Unguarded mutation) | Mutex vs atomic vs immutable copy vs channel |
| H6 (State explosion) | Decompose vs add abstraction layer vs accept + document |
| H7 (Stale cache) | TTL vs subscription vs invalidation vs accept staleness |
| H8 (Non-atomic composite) | Database transaction vs saga vs idempotent retry |
| H9 (Livelock) | Jitter/backoff vs token-based arbitration vs queue |
| H11 (Priority inversion) | Priority inheritance vs priority ceiling vs separate pools |

### Tier 3 — Architectural Recommendation (Cannot Auto-Fix)

Some hazards reveal a design problem, not a code problem. These get a written
recommendation, not a code patch.

Examples:
- H6 with state space > 10^6 → "Consider event sourcing or CQRS to decompose
  this into independently analyzable subsystems"
- H11 across microservices → "Introduce a priority queue at the API gateway
  layer rather than fixing at the service level"
- Multiple H8s in the same flow → "This flow needs a saga orchestrator; patching
  individual steps will create new H8s elsewhere"

### Resolution Verification Loop

After any fix is applied (Tier 1 auto or Tier 2 developer-chosen):

1. Re-run Phase 1 (extract state model) on the modified code
2. Re-run Phase 2 (hazard analysis) — confirm the original hazard is gone
3. Check for **new hazards introduced by the fix** (common! adding a mutex can
   create H2 if another mutex already exists in the path)
4. Re-run the test harness from Phase 4 — it should now pass
5. Report: "H[N] resolved. No new hazards introduced." or "H[N] resolved, but
   new H[M] introduced — see below."

### Resolution Output Format

```
## Resolution Summary

| Hazard | Tier | Action | Status |
|---|---|---|---|
| H3 — Unguarded counter | Tier 2 | Applied Option A (mutex) | ✅ Resolved, no new hazards |
| H4 — Missing timeout error | Tier 1 | Auto-applied error state | ✅ Resolved |
| H2 — Lock ordering in auth flow | Tier 2 | Proposed 3 options, awaiting choice | ⏳ Pending |
| H6 — 10^8 state space | Tier 3 | Architectural recommendation issued | 📋 Advisory |
```

---

## Example Trigger Phrases and Expected Behavior (Updated)

| User says / does | Mode | Skill action |
|---|---|---|
| Shares code with threads/locks/async (no explicit request) | Auto-trigger | Lightweight scan → graduated response (Level 0–3 per `references/auto-trigger.md`) |
| "Is this thread-safe?" | Explicit | Full analysis (Phases 1–3, H1–H12), harnesses for high-confidence hazards |
| "Fix the concurrency bugs in this file" | Explicit | Full analysis + Phase 5 resolution (Tier 1 auto-apply, Tier 2 proposals) |
| "Model the states in this service" | Explicit | Phase 1 only: extract and visualize the state model |
| "What happens if two users hit this endpoint simultaneously?" | Explicit | Focused analysis on H1, H3, H8, H11 for that endpoint |
| "Check this for deadlocks" | Explicit | Focused analysis on H2, H12 (lock graph), H9 |
| "I keep getting stale data in my React app" | Explicit | Focused analysis on H7, stale closures, + fix proposals |
| "Review this distributed system design" | Explicit | Full analysis with focus on H6, H8, H11, distributed patterns |
| "Generate tests for the race conditions you found" | Explicit | Phase 4 only: harnesses for previously identified hazards |
| "How confident are you about these findings?" | Explicit | Re-display Phase 2b confidence scores with rationale |
| "Apply the fixes" | Explicit | Phase 5 Tier 1 auto-apply + Tier 2 proposals for the rest |
