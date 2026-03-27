---
name: state-machine-analyzer
version: 2.0.0
description: >
  Analyze code and systems as state machines to find concurrency bugs, race conditions,
  deadlocks, state leaks, and dangerous transitions.

  NEW IN v2: This skill now runs REAL static analysis engines before LLM reasoning.
  For Python files, it executes actual AST-based analyzers that produce findings with
  real line numbers, real lock graphs with real cycle detection, and real test harnesses
  with forced interleavings — not LLM-generated estimates.

  ARCHITECTURE:
  - analyzers/lock_graph.py   → Real directed lock graph + DFS cycle detection (H2/H12)
  - analyzers/race_detector.py → Real AST parse + lock context tracking (H3)
  - analyzers/harness_gen.py  → Parameterized deterministic test harness generator
  - analyzers/analyze.py      → Orchestrator: runs all above, outputs unified JSON.
                               Merging with LLM reasoning happens at the skill workflow
                               level (Phases 1–5 below), not inside analyze.py itself.

  HOW IT WORKS:
  1. Claude Code executes the static analyzers as subprocess calls
  2. Analyzers output JSON with real findings (line numbers, variable names, cycle paths)
  3. Claude Code collects that JSON and uses it as ground truth
  4. LLM reasoning phase handles hazards the static analyzers cannot compute
     (H1 TOCTOU semantics, H4 missing error states, H6 state explosion, H7 stale cache,
      H8 non-atomic composites, H9 livelock, H10 zombie states, H11 priority inversion)
  5. Combined report separates statically-proven findings from LLM-reasoned findings

  This is the honest hybrid: real computation where computation is possible,
  structured LLM reasoning where it is not.

  MODE 1 — AUTO-TRIGGER (Passive Sentinel): Activates automatically when code with
  concurrency primitives is shared. For Python: runs static analyzers first.
  Read references/auto-trigger.md for graduated response rules.

  MODE 2 — EXPLICIT INVOCATION: Full 5-phase pipeline including static analysis.
---

# State Machine Analyzer v2

A Turing-inspired skill that models programs as formal state machines and identifies
dangerous state transitions — using **real static analysis engines** for what can be
computed, and structured LLM reasoning for what cannot.

> "A Turing machine is defined by its states and transitions.
> So is every bug in your concurrent system."

---

## What Changed in v2

| Claim in v1 | Reality in v1 | Reality in v2 |
|---|---|---|
| "Lock graph cycle detection" | LLM pattern matching | Real AST parse + DFS on directed graph |
| "Deterministic test harnesses" | LLM-generated test code | Parameterized templates with forced interleavings |
| "Confidence scores" | LLM uncertainty estimate | Backed by real evidence (line numbers, graph edges) |
| "Extracts the state model" | LLM reasoning | LLM reasoning (honest — no AST for this) |
| "Activates automatically" | LLM follows instruction | LLM follows instruction (honest — no runtime hook) |

The static analyzers are real Python programs that run via `bash` tool.
The LLM reasoning phases are clearly labeled as such.

---

## Architecture

```
User shares code
      │
      ▼
[Claude Code detects concurrency signals]
      │
      ├── Python file? ──► Run static analyzers via bash:
      │                    • lock_graph.py    → real lock graph + cycle detection
      │                    • race_detector.py → real AST + lock context tracking
      │                    • Results: JSON with line numbers, variable names, edges
      │
      └── Any language ──► LLM reasoning phase:
                           • H1 TOCTOU (semantic understanding required)
                           • H4 Missing error states
                           • H6 State explosion
                           • H7 Stale cache / cache incoherence
                           • H8 Non-atomic composite transitions
                           • H9 Livelock / spin
                           • H10 Zombie states / resource leaks
                           • H11 Priority inversion
                     │
                     ▼
           Merge: static findings + LLM findings
           Label each by source: "Static Analysis" vs "LLM Reasoning"
                     │
                     ▼
           Generate harnesses for high-confidence findings
           (static findings → parameterized templates,
            LLM findings → template-based with noted limitations)
```

---

## Running the Static Analyzers

### When a Python file is shared, Claude Code MUST run these first:

```bash
# Full analysis with harness generation
python analyzers/analyze.py <file.py> --harness

# Lock graph only (H2/H12)
python analyzers/lock_graph.py <file.py> --json

# Race condition only (H3)
python analyzers/race_detector.py <file.py> --json

# Generate a specific harness
python analyzers/harness_gen.py --hazard H2 --lock-a mutex_a --lock-b mutex_b
python analyzers/harness_gen.py --hazard H3 --var counter --n-threads 10
```

### Reading the JSON output

The orchestrator (`analyze.py`) outputs:
```json
{
  "summary": {
    "total_hazards": 3,
    "critical": 2,
    "high_confidence": 2,
    "lock_cycles_detected": 1,
    "unguarded_mutations": 2,
    "static_analysis_method": "Python AST (ast module) + directed graph DFS"
  },
  "static_analysis": {
    "static_analysis_method": "Python AST (ast module) + directed graph DFS",
    "lock_graph": {
      "locks_found": ["lock_a", "lock_b"],
      "cycles": 1,
      "edges": 2
    },
    "race_detector": {
      "concurrency_signals": ["threading"],
      "mutations_total": 2,
      "mutations_unguarded": 2
    }
  },
  "hazards": [
    {
      "hazard_id": "H12",
      "hazard_name": "Lock Graph Cycle (Deadlock)",
      "severity": "CRITICAL",
      "source": "lock_graph.py (Python AST + DFS)",
      "analysis_method": "Python ast module → directed lock graph → DFS cycle detection",
      "cycle": ["lock_a", "lock_b", "lock_a"],
      "evidence": [
        {"function": "thread_a", "holds": "lock_a", "line_held": 15, "acquires": "lock_b", "line_acquired": 18},
        {"function": "thread_b", "holds": "lock_b", "line_held": 25, "acquires": "lock_a", "line_acquired": 28}
      ],
      "confidence_score": 0.90,
      "confidence_tier": "HIGH"
    }
  ]
}
```

Use this JSON as ground truth. Do not re-reason about findings the static
analyzer has already confirmed with line numbers. Present them as proven.

---

## Workflow

### Phase 0: Static Analysis (Python only, run FIRST)

Before any LLM reasoning, execute the static analyzers and collect their output:

```bash
python analyzers/analyze.py <file.py> --json
```

Parse the JSON. For each hazard in the output:
- Mark it as `[STATIC ANALYSIS — PROVEN]` in the report
- Use the actual line numbers and variable names from the JSON
- Do not add uncertainty to findings with confidence >= 0.85 — they are directly evidenced

For `.go` files, run the Go analyzer instead:
```bash
python analyzers/analyze.py <file.go> --json
```
The Go analyzer (go_analyzer.go) supports H3, H10, H12, and WaitGroup mismatch detection.
Binary must be pre-built: `cd analyzers && go build -o go_analyzer go_analyzer.go`.

For all other languages, skip Phase 0 and proceed to Phase 1 (LLM reasoning).
Note in the report: "Static analysis not yet available for [language]. LLM reasoning only."

### Phase 1: Extract the State Model (LLM Reasoning)

Read the code and identify:

1. **States** — The distinct conditions the system can be in.
2. **Transitions** — What causes state changes (function calls, API requests, timers, signals).
   Pay special attention to **implicit transitions** (timeouts, GC, OOM kills).
3. **Shared Resources** — Anything touched by more than one actor.
4. **Actors** — Threads, goroutines, async tasks, microservices, cron jobs.

Output:
```
STATES: [list]
TRANSITIONS: [from_state -> to_state : trigger / guard]
SHARED RESOURCES: [resource : accessed_by : protection_mechanism]
ACTORS: [list of concurrent actors]
```

### Phase 2: Hazard Analysis

#### Statically-computed hazards (Python only — from Phase 0 JSON):

**H3 — Unguarded Shared Mutation** — direct AST evidence, confidence 0.85
**H12 — Lock Graph Cycle** — real cycle detection, confidence 0.90

Present these as confirmed findings with line numbers. Skip re-analysis.

#### LLM-reasoned hazards (all languages):

**H1 — TOCTOU** — Check-then-act without atomicity. Look for `if exists: use`.
**H2 — Lock Ordering** — Two actors acquiring same locks in different orders.
(If Python: static analyzer already handled H12; use H2 for cross-function analysis
that the AST walker may have missed.)
**H4 — Missing Error/Terminal States** — External dependencies with no failure edge.
**H5 — Phantom States** — Enum variants unreachable or unhandled.
**H6 — State Explosion** — M^N combined states in distributed systems.
**H7 — Stale Cache** — Cached state with no TTL or invalidation.
**H8 — Non-Atomic Composite Transitions** — Multi-step operations without transactions.
**H9 — Livelock / Spin** — Retry loops without jitter.
**H10 — Zombie State / Resource Leak** — State entered but never exited.
**H11 — Priority Inversion** — High-priority actor blocked by low-priority lock holder.

For full hazard definitions see the original skill content below.

#### Phase 2b: Confidence Scoring

Statically-proven findings: start at 0.85, adjust only for known language mitigations.
LLM-reasoned findings: start at 0.5, adjust per factors in original skill.

**Source must be labeled in every finding:**
- `[STATIC — line N]` for findings from static analyzers
- `[LLM REASONING]` for findings from LLM phase

### Phase 3: Generate Report

#### 3a. State Diagram (Mermaid)

Generate `stateDiagram-v2` with hazard annotations.

#### 3b. Hazard Report

```
## [SEVERITY] H[N] — [Hazard Name]  |  Confidence: [score] ([tier])
**Source:** [STATIC ANALYSIS — line N] or [LLM REASONING]
**Where:** [file/function/line]
**States involved:** [from_state -> to_state]
**Scenario:** [concrete step-by-step]
**Confidence rationale:** [evidence basis]
**Fix:** [recommendation]
**Test harness:** [generated or reference]
```

#### 3c. State Space Summary

```
Total states identified: N
Hazards found: X critical, Y warning, Z info
  - Statically proven (HIGH confidence): [count] — from AST/graph analysis
  - LLM-reasoned (MEDIUM confidence): [count] — from structured reasoning
  - LOW confidence: [count]
Static analyzers run: [yes/no, language]
Lock graph cycles: [count from real graph traversal]
Unguarded mutations: [count from real AST parse]
```

### Phase 4: Test Harness Generation

For statically-confirmed hazards (H3, H12):
```bash
# Generate real deterministic harness
python analyzers/harness_gen.py --hazard H3 --var [variable_name]
python analyzers/harness_gen.py --hazard H2 --lock-a [lock1] --lock-b [lock2]
```

Run it via bash and show the output. Present the actual test file path.

For LLM-reasoned hazards: use templates from `references/harness-templates.md`.
Label clearly: "This harness is template-based, not statically derived."

### Phase 5: Resolution

Same three-tier structure as v1. After any fix:
1. Re-run static analyzers: `python analyzers/analyze.py <file.py> --json`
2. Confirm the hazard is gone from JSON output
3. Re-run the generated harness — it should now pass
4. Report: "H[N] resolved — confirmed by re-running static analysis. No new cycles detected."

---

## Hazard Catalog (Full — for LLM Reasoning Phase)

### H1 — TOCTOU (Time-of-Check-to-Time-of-Use)
Pattern: State checked in one step, acted on later, with no atomicity guarantee.
Example: `if file_exists(f): open(f)` — file can be deleted between check and use.
Severity: CRITICAL for security (auth checks), WARNING otherwise.

### H2 — Lock Ordering Violation (Deadlock Risk)
Pattern: Two actors acquire the same locks in different orders.
**Note: For Python, prefer H12 via lock_graph.py — it catches cross-function cycles.**
Severity: CRITICAL.

### H3 — Unguarded Shared Mutation
Pattern: Shared resource written without synchronization.
**Note: For Python, use race_detector.py output. For other languages, LLM reasoning.**
Severity: CRITICAL for writes, WARNING for reads.

### H4 — Missing Error/Terminal States
Pattern: Transitions with external dependencies have no failure edge.
Severity: WARNING.

### H5 — Phantom States (Unreachable or Unhandled)
Pattern: Enum variants defined but never reached, or reached but never handled.
Severity: INFO if unreachable, WARNING if reachable but unhandled.

### H6 — State Explosion
Pattern: N components × M states = M^N combined states.
Report the combinatorial size. Suggest decomposition.
Severity: WARNING.

### H7 — Stale State / Cache Incoherence
Pattern: Cached state with no TTL or invalidation mechanism.
Severity: WARNING, CRITICAL at security boundaries.

### H8 — Non-Atomic Composite Transitions
Pattern: Multi-step operation with no transaction or compensation.
Example: debit(A) + credit(B) — credit can fail after debit succeeds.
Severity: CRITICAL for data integrity.

### H9 — Livelock / Spin
Pattern: Actors retrying in sync with no progress.
Look for: retry loops without jitter/backoff.
Severity: WARNING.

### H10 — Zombie State / Resource Leak
Pattern: State entered but never exited, holding resources indefinitely.
Look for: connections, file handles, goroutines with no cleanup path.
Severity: CRITICAL in production.

### H11 — Priority Inversion
Pattern: High-priority actor blocked by low-priority lock holder while
medium-priority actors preempt the low-priority one.
Classic: Mars Pathfinder (1997).
Check: shared pools, mixed-priority thread pools, DB locks across priority levels.
Severity: CRITICAL for real-time/latency-sensitive paths.

### H12 — Lock Graph Cycle (Deadlock via Graph Analysis)
Pattern: Directed lock acquisition graph has a cycle.
**For Python: use lock_graph.py (real DFS). For Go: use go_analyzer. For other languages: LLM reasoning.**
Catches cycles where no single function alone reveals the deadlock — each function
contributes one direction of the lock ordering, and the cycle only appears when all
functions' acquisition sequences are combined in the lock graph.
**Limitation:** Does not perform call-chain (interprocedural) analysis. If function A holds
lock X and *calls* function B which acquires lock Y (without A itself acquiring Y), this
cycle will not be detected. Each function's acquisitions are analyzed in isolation.
Use LLM reasoning (H2) to cover call-chain scenarios.
Severity: CRITICAL.

---

## Language Support

| Language | Static Analysis | LLM Reasoning |
|---|---|---|
| Python | ✅ lock_graph.py + race_detector.py | ✅ All hazards |
| Go | ✅ go_analyzer (go/ast + go/parser + DFS) — build: `cd analyzers && go build -o go_analyzer go_analyzer.go` | ✅ All hazards |
| JavaScript/TypeScript | ❌ (planned) | ✅ All hazards |
| Java | ❌ (planned) | ✅ All hazards |
| Rust | ❌ (planned — ownership model reduces scope) | ✅ unsafe blocks, Arc<Mutex> nesting |

When static analysis is not available for a language, state this explicitly in
the report header: "Static analysis not available for [language]. Using LLM
structured reasoning. Findings are reasoned estimates, not statically proven."

---

## Honesty Rules

These rules prevent the skill from overclaiming.

1. **Never call LLM output "static analysis."** Label findings by source.
2. **Never call a template harness "deterministic" unless it uses barriers.**
   The generated harnesses from harness_gen.py use barriers. Template harnesses
   from references/harness-templates.md are labeled "template-based."
3. **Never say a hazard is "confirmed" unless it came from the static analyzer.**
   LLM-reasoned findings are "potential" or "likely" until verified.
4. **Always state when static analysis is not available for a language.**
5. **Confidence scores for LLM findings are estimates.** Say so.

---

## Reference Files

- `references/auto-trigger.md` — Signal detection, graduated response, anti-annoyance rules
- `references/harness-templates.md` — Template harnesses for all hazard types
- `analyzers/lock_graph.py` — Real lock graph cycle detector (Python)
- `analyzers/race_detector.py` — Real unguarded mutation detector (Python)
- `analyzers/harness_gen.py` — Deterministic harness generator
- `analyzers/analyze.py` — Orchestrator
