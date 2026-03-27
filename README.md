# State Machine Analyzer v2

A Turing-inspired Claude Code skill that models programs as formal state machines
and identifies dangerous state transitions — using **real static analysis** for
what can be computed, and structured LLM reasoning for what cannot.

> "A Turing machine is defined by its states and transitions.
> So is every bug in your concurrent system."

---

## What's New in v2 — Real Static Analysis

| Feature | v1 | v2 |
|---|---|---|
| Lock graph cycle detection | LLM pattern matching | Real AST + DFS on directed graph |
| Findings include line numbers | No | Yes (from AST parse) |
| Deterministic test harnesses | LLM-generated templates | Parameterized generators with barriers |
| Confidence scores | LLM estimates | Backed by real evidence |
| Findings labeled by source | No | Yes: [STATIC] vs [LLM REASONING] |

---

## Architecture

```
State-Machine-Analyzer-v2/
├── state-machine-analyzer-SKILL.md   ← Skill definition (install this in Claude Code)
├── analyzers/
│   ├── analyze.py                    ← Orchestrator: runs all static analyzers
│   ├── lock_graph.py                 ← Real lock graph builder + DFS cycle detection
│   ├── race_detector.py              ← Real AST parser + lock context tracker
│   └── harness_gen.py                ← Deterministic test harness generator
├── references/
│   ├── auto-trigger.md               ← Signal detection + graduated response model
│   └── harness-templates.md          ← Template harnesses for all hazard types
└── bugs/                             ← Test corpus
    ├── python/race_condition.py
    ├── go/deadlock.go
    ├── javascript/async_race.js
    ├── java/ThreadingBugs.java
    └── rust/concurrency_bugs.rs
```

---

## Installation

**Requirements:** Python 3.8+ (no pip packages — stdlib only)

### Step 1 — Copy support folders to your project root

The skill runs `python analyzers/analyze.py` from your project's working directory,
so `analyzers/` and `references/` must be reachable from the project root.

```bash
# From inside your project:
cp -r /path/to/state-machine-analyzer-v2/analyzers ./analyzers
cp -r /path/to/state-machine-analyzer-v2/references ./references
```

Or if you're using this repo directly as the project root, they're already in place.

### Step 2 — Register the skill with Claude Code

```bash
mkdir -p .claude/skills
cp /path/to/state-machine-analyzer-v2/state-machine-analyzer-SKILL.md .claude/skills/
```

Add this line to your `CLAUDE.md`:

```
@.claude/skills/state-machine-analyzer-SKILL.md
```

### Step 3 — Verify the installation

Run this against the included test corpus:

```bash
python analyzers/analyze.py bugs/python/race_condition.py
```

Expected output: at least one `CRITICAL` H3 finding (unguarded mutation on `counter`)
with a real line number. If you see that, the static analyzers are working.

### Step 4 — Go support (optional)

```bash
cd analyzers && go build -o go_analyzer go_analyzer.go && cd ..
python analyzers/analyze.py bugs/go/deadlock.go
```

### Understanding harness results

Harnesses use two different conventions depending on the hazard type:

| Harness | Bug present | Bug fixed |
|---|---|---|
| H1 (TOCTOU), H2 (Deadlock) | pytest **PASSES** — the race/deadlock was triggered as expected | pytest **FAILS** — the hazard no longer manifests |
| H3 (Race), H8 (Non-atomic), H10 (Leak) | pytest **FAILS** with "H[N] CONFIRMED" — invariant violation detected | pytest **PASSES** — invariant holds |

This is intentional. H1/H2 assert that the hazard triggered. H3/H8/H10 assert that an invariant holds — they fail to confirm the bug.

### Run the static analyzers directly

```bash
# Full analysis with harness generation
python analyzers/analyze.py myfile.py --harness

# Lock graph only
python analyzers/lock_graph.py myfile.py

# Race conditions only
python analyzers/race_detector.py myfile.py

# Generate a specific harness
python analyzers/harness_gen.py --hazard H2 --lock-a lock_accounts --lock-b lock_sessions
```

---

## Honest Scope

### What the static analyzers actually compute:
- **H3 (Unguarded Mutation)**: Real Python AST parse. Finds module-level variables
  mutated via augmented assignment (`+=`, `-=`, `*=` etc.) inside threaded functions
  without a detected lock context. Reports exact line numbers.
  **Known limitation:** Method-call mutations (`list.append()`, `dict.update()`,
  `dict[key] = val`) are not detected — only augmented assignments are.
- **H12 (Lock Graph Cycles)**: Real directed graph built from AST. DFS cycle detection.
  Reports the exact cycle and which functions create each edge.
  **Known limitation:** Interprocedural (cross-function call chain) cycles are not
  detected. If `func_a()` holds lock X and calls `func_b()` which acquires lock Y,
  the cycle is invisible to the analyzer. Use LLM reasoning (H2) for those cases.
- **Deterministic harnesses**: Real code with `threading.Event` signals that force
  specific interleavings. Not "run 1000 times and hope."

### What the LLM reasoning phase provides:
- H1, H4, H5, H6, H7, H8, H9, H10, H11 — structured reasoning, not computation
- For Python: the above 9 hazard types are LLM-reasoned; H3 and H12 are static
- For Go (if built): H3, H10, H12 and WaitGroup mismatches are static; remainder is LLM-reasoned
- JS, Java, Rust — LLM reasoning only (static analyzers planned)
- Architectural recommendations and fix proposals

Every finding in the report is labeled `[STATIC ANALYSIS]` or `[LLM REASONING]`
so you know what you're looking at.

---

## Language Support

| Language | Static Analyzers | LLM Reasoning |
|---|---|---|
| Python | ✅ Full (H3, H12) — works out of the box | ✅ All hazards |
| Go | ✅ H3, H10, H12, WaitGroup — requires build: `cd analyzers && go build -o go_analyzer go_analyzer.go` | ✅ All hazards |
| JavaScript/TypeScript | ❌ Planned | ✅ All hazards |
| Java | ❌ Planned | ✅ All hazards |
| Rust | ❌ Planned | ✅ All hazards |

---

## The Hazard Catalog

Same 12 patterns as v1 (H1–H12). See `state-machine-analyzer-SKILL.md` for full definitions.

---

## When to Use This vs. Runtime Tools

| Tool | What it catches | When |
|---|---|---|
| This skill (static) | Lock ordering, unguarded mutation — from code structure | Pre-PR, code review |
| This skill (LLM) | Architectural patterns, missing states, design flaws | Design review |
| `go test -race` | Actual data races at runtime | CI |
| ThreadSanitizer | Runtime races in JVM | CI, load tests |
| Helgrind | Memory + threading errors | Deep debugging |

The static analyzers catch things runtime tools miss (structural lock ordering,
unguarded shared state without needing it to manifest). Runtime tools catch things
static analysis misses (non-deterministic races under real scheduling). Use both.
