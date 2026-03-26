# State Machine Analyzer

A Turing-inspired Claude Code skill that models programs as formal state machines
and identifies dangerous state transitions — race conditions, deadlocks, resource
leaks, phantom states, priority inversion, and state explosion risks.

> "A Turing machine is defined by its states and transitions.
> So is every bug in your concurrent system."

---

## What It Does

Most concurrency bugs are invisible to syntax checkers, linters, and even runtime
tools under light load. They only appear when two threads hit the same code at the
exact wrong moment — which is exactly when your production system is under peak
load and you can least afford it.

This skill treats code not as text but as a **formal state system**. It extracts
every state the program can be in, every transition between states, every shared
resource, and every actor that can trigger a transition — then systematically
checks for 12 categories of dangerous patterns.

---

## Quick Start

### Auto-Trigger (No Setup Required)

Just share any code with threads, locks, async/await, goroutines, or channels.
The skill activates automatically and scans in the background. If it finds
something critical, it tells you. If it finds nothing, it stays silent.

```
[You paste a Go function using sync.Mutex]
[Skill detects Tier A signal, runs lightweight scan]
[Finds lock ordering violation → Level 2 flag appears]
```

### Explicit Analysis

Ask directly to get the full 5-phase report:

```
"Is this thread-safe?"
"Check this for deadlocks"
"What happens if two users hit this endpoint simultaneously?"
"Fix the concurrency bugs in this file"
"Model the states in this service"
```

---

## Two Modes of Operation

### Mode 1 — Passive Sentinel (Auto-Trigger)

Activates automatically when code with concurrency primitives is shared —
even if you asked for something completely unrelated like "add logging" or
"refactor this function". The concurrency review happens alongside whatever
you asked for.

Responds at one of four levels based on what it finds:

| Level | Condition | Response |
|-------|-----------|----------|
| 0 — Silence | No hazards found | Nothing — your original request answered normally |
| 1 — Shoulder Tap | WARNING hazards only | One plain-English sentence appended to the response |
| 2 — Flag | CRITICAL hazards present | Callout block listing findings, offer to run full analysis |
| 3 — Full Report | Critical data integrity / deadlock / 3+ criticals | Complete Phase 1–5 analysis, then answers your original request |

### Mode 2 — Explicit Invocation

Triggered by specific phrases. Runs the complete 5-phase pipeline:
Phase 1 (state model) → Phase 2 (hazard analysis) → Phase 3 (report + diagram)
→ Phase 4 (test harnesses) → Phase 5 (fix proposals).

---

## The Hazard Catalog

The skill checks for 12 hazard patterns:

| ID | Hazard | Severity | What It Catches |
|----|--------|----------|-----------------|
| H1 | TOCTOU | CRITICAL / WARNING | Check-then-act on shared resource without atomicity |
| H2 | Lock Ordering Violation | CRITICAL | Two actors acquiring same locks in opposite orders |
| H3 | Unguarded Shared Mutation | CRITICAL / WARNING | Shared resource written without synchronization |
| H4 | Missing Error / Terminal State | WARNING | External dependency with no failure edge |
| H5 | Phantom States | INFO / WARNING | Enum variants defined but unreachable or unhandled |
| H6 | State Explosion | WARNING | M^N combined states making reasoning impossible |
| H7 | Stale State / Cache Incoherence | WARNING / CRITICAL | Cached state with no TTL or invalidation |
| H8 | Non-Atomic Composite Transitions | CRITICAL / WARNING | Multi-step operation with no transaction or saga |
| H9 | Livelock / Spin | WARNING | Actors retrying in sync with no progress |
| H10 | Zombie State / Resource Leak | CRITICAL | State entered but never exited, holding resources |
| H11 | Priority Inversion | CRITICAL / WARNING | High-priority actor starved by low-priority lock holder |
| H12 | Lock Graph Cycle | CRITICAL | Deadlock via cross-function call graph — invisible in any single function |

---

## Confidence Scoring

Every finding gets a **0.0–1.0 confidence score** — not just a severity label.
This prevents alert fatigue by making the signal-to-noise ratio explicit.

| Tier | Score | Meaning |
|------|-------|---------|
| HIGH | 0.8–1.0 | Direct code evidence. Fix immediately. |
| MEDIUM | 0.5–0.79 | Likely real, depends on runtime conditions. Investigate. |
| LOW | 0.2–0.49 | Possible false positive. Worth noting. |
| SPECULATIVE | 0.0–0.19 | Structural similarity only. Appendix only. |

Scores start at 0.5 and adjust based on: direct code evidence (+0.2 to +0.3),
known language patterns (+0.1), existing protection that may be insufficient
(-0.1), language/runtime prevention (-0.3), and whether the analysis is based
on a description rather than actual code (-0.2).

In auto-trigger mode, only findings with confidence ≥ 0.7 are surfaced.

---

## The 5-Phase Pipeline (Explicit Mode)

### Phase 1 — Extract State Model
Identifies all states, transitions, shared resources, and concurrent actors.
Produces a structured `STATES / TRANSITIONS / SHARED RESOURCES / ACTORS` model.
Handles both code and verbal system descriptions.

### Phase 2 — Hazard Analysis
Applies all 12 hazard patterns against the state model. Each finding records:
the hazard type, states involved, severity, a concrete step-by-step trigger
scenario, and a confidence score with rationale.

### Phase 3 — Generate Report
Three outputs:
- **State diagram** (Mermaid `stateDiagram-v2`) with hazard annotations and
  a separate lock graph diagram for H12 findings
- **Structured hazard report** per finding — location, states, scenario,
  confidence rationale, fix pointer
- **State space summary** — total states, transitions, hazard counts by
  severity and confidence tier, combinatorial size, decomposition advice

### Phase 4 — Test Harness Generation
For each hazard with confidence ≥ 0.5, generates a minimal reproducer (< 50
lines) that is:
- **Deterministic** — uses barriers and forced interleavings, not random timing
- **Asserting on the broken invariant** — final value, timing threshold,
  resource count, error type
- **Annotated** — comments show the exact event sequence that triggers the bug
- **Runnable** — includes a single command to execute the test

Templates exist for H1, H2/H12, H3, H4, H7, H8, H10, H11 across Python,
Go, JavaScript, Java, and Rust.

### Phase 5 — Resolution
Three-tier fix strategy:

**Tier 1 — Auto-Apply:** Safe, additive fixes applied without asking (H4, H5,
H10). Must not change happy-path behavior. Always includes a `FIXME` comment.
Verifies no new hazards are introduced after applying.

**Tier 2 — Ranked Alternatives:** Multiple fix options with explicit trade-off
profiles for H1, H2/H12, H3, H6, H7, H8, H9, H11. Each option scores its
own resolution confidence and flags new risks it might introduce.

**Tier 3 — Architectural Recommendation:** Written advisory for design-level
problems that cannot be fixed with a code patch (large H6 state spaces, H11
across microservices, repeated H8s needing a saga orchestrator).

After any fix: re-runs Phase 1 and Phase 2 to confirm the hazard is gone and
no new hazards were introduced.

---

## Language Support

| Language | Key Patterns Checked |
|----------|----------------------|
| Python | GIL misconceptions on compound ops, `asyncio.gather` error handling, `multiprocessing` shared state |
| Go | Goroutine + shared map/variable without channel or mutex, unbuffered channel deadlocks, `WaitGroup` mismatches, context leak |
| JavaScript / TypeScript | Async/await TOCTOU, React stale closures, microtask flooding as priority inversion |
| Java | `synchronized` lock ordering, `ConcurrentHashMap` compound ops, `volatile` atomicity confusion, missing priority inheritance |
| Rust | `Arc<Mutex<T>>` nesting deadlocks, non-reentrant mutex self-deadlock, `unsafe` block hazards, tokio async races |
| Distributed Systems | Split-brain, partition handling, eventual consistency violations, saga compensation gaps, distributed lock fencing |

---

## Anti-Annoyance Rules

The skill is designed not to become noise:

- **One tap per session per subsystem** — won't repeat the same warning after giving it once
- **Never interrupts a debug session** — finishes your immediate problem first
- **No double-reporting** — if full analysis was already run, references prior findings instead of repeating them
- **Respects dismissals** — "I know" / "not relevant" / "ignore that" suppresses that hazard class for the session
- **Framework-aware** — does not flag hazards that your detected framework provably handles

---

## Configuration

Add to your code or `CLAUDE.md` to configure sensitivity:

```
# state-machine-analyzer: sensitivity=low      → only Level 3 triggers (critical only)
# state-machine-analyzer: sensitivity=medium   → Level 2+ triggers (default)
# state-machine-analyzer: sensitivity=high     → Level 1+ triggers (all warnings)
# state-machine-analyzer: disable              → no auto-trigger in this file
# state-machine-analyzer: explicit-only        → no auto-trigger this session
```

---

## File Structure

```
State-Machine-Analyzer/
├── README.md                          ← this file
├── state-machine-analyzer-SKILL.md   ← skill definition (main workflow, hazard catalog)
├── state-machine-analyzer.skill      ← compiled skill binary
├── references/
│   ├── auto-trigger.md               ← signal detection catalog, graduated response
│   │                                    model, anti-annoyance rules, config hooks
│   └── harness-templates.md          ← deterministic test harness templates
│                                        for H1–H11 across all 5 languages
└── bugs/                             ← test corpus — synthetic bugs for validation
    ├── python/race_condition.py      ← H1, H3, H4, H8, H10, H11
    ├── go/deadlock.go                ← H2, H3, H9, H10, H12
    ├── javascript/async_race.js      ← H1, H5, H7, H8, H11
    ├── java/ThreadingBugs.java       ← H2, H3, H8, H11, H12
    └── rust/concurrency_bugs.rs      ← H2, H4, H8, H10, H12
```

---

## Test Results

The skill was validated against 27 synthetic bugs across all 5 languages:

| Language | Bugs Planted | Caught | Missed | False Positives |
|----------|-------------|--------|--------|-----------------|
| Python | 6 | 6 | 0 | 0 |
| Go | 5 | 5 | 0 | 0 |
| JavaScript | 5 | 5 | 0 | 0 |
| Java | 6 | 6 | 0 | 0 |
| Rust | 5 | 5 | 0 | 0 |
| **Total** | **27** | **27** | **0** | **0** |

All 27 findings were HIGH confidence (≥ 0.85). Several bonus bugs not in the
declared set were also caught (secondary defects and self-deadlock paths).

---

## When to Use This vs. Runtime Tools

This skill and runtime race detectors are **complementary**, not competing:

| Tool | What it catches | When to use |
|------|----------------|-------------|
| This skill | Structural patterns: wrong lock ordering, missing atomicity, unguarded shared state, architectural design flaws | Code review, pre-PR, architecture design |
| `go test -race` | Actual data races at runtime under real scheduling | CI, integration tests |
| Java ThreadSanitizer | Runtime race detection in JVM | CI, load tests |
| Helgrind / Valgrind | Memory and threading errors at runtime | Deep debugging |

The skill catches things runtime tools miss (H11, H12, H8, H6, H5) because
they require reasoning about structure and intent, not just observed execution.
Runtime tools catch things the skill misses — non-deterministic races that only
manifest under specific scheduling. Use both.
