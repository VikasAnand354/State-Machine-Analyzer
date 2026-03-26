# Auto-Trigger System: Passive Concurrency Sentinel

This document defines how the State Machine Analyzer operates as a **reactive
guardian** — triggering automatically when it detects concurrency-relevant code,
without waiting for the developer to ask.

---

## Design Philosophy

The developer's mental model should be: "I have a senior concurrency engineer
looking over my shoulder who taps me on the shoulder when something looks
dangerous, stays quiet when things are fine, and never cries wolf."

Three properties make this work:

1. **Low false-positive rate** — If it speaks up too often about non-issues,
   the developer learns to ignore it. Worse than not existing.
2. **Graduated response** — A 1-line warning for minor signals, a full report
   only for serious findings. Never dump a 200-line analysis for a single
   `async` keyword.
3. **Non-blocking** — Analysis happens after the developer finishes their
   thought (after they share code / describe a change), not interrupting
   mid-flow.

---

## Signal Detection: What Triggers Auto-Analysis

### Primary Signals (High Confidence — Always Trigger)

These patterns in code or conversation indicate concurrency-relevant work
is happening. When detected, auto-trigger at minimum a lightweight scan.

#### Code-Level Signals

Scan any code the user shares (pastes, uploads, asks about) for these tokens.
A SINGLE match from this list is sufficient to trigger.

**Thread / Process Primitives:**
- Python: `threading.Thread`, `multiprocessing.Process`, `concurrent.futures`,
  `asyncio.create_task`, `asyncio.gather`, `asyncio.Lock`, `asyncio.Semaphore`
- Go: `go func`, `go `, `sync.Mutex`, `sync.RWMutex`, `sync.WaitGroup`,
  `chan `, `select {`, `sync.Once`, `sync.Map`, `sync.Pool`
- Java: `synchronized`, `ReentrantLock`, `Semaphore`, `CountDownLatch`,
  `CyclicBarrier`, `ExecutorService`, `CompletableFuture`, `volatile`,
  `AtomicInteger`, `ConcurrentHashMap`, `@Async`
- Rust: `Arc<Mutex<`, `Arc<RwLock<`, `tokio::spawn`, `async fn`,
  `std::thread::spawn`, `crossbeam`, `rayon::`, `mpsc::`
- JavaScript/TypeScript: `Promise.all`, `Promise.race`, `Promise.allSettled`,
  `Worker`, `SharedArrayBuffer`, `Atomics.`, `new Worker`, `cluster.fork`
- C/C++: `pthread_`, `std::thread`, `std::mutex`, `std::lock_guard`,
  `std::atomic`, `std::condition_variable`, `std::future`, `#pragma omp`

**Database / Distributed Signals:**
- `BEGIN TRANSACTION`, `SELECT ... FOR UPDATE`, `LOCK TABLE`
- `SERIALIZABLE`, `READ COMMITTED`, `REPEATABLE READ` (isolation levels)
- Distributed lock libraries: `redlock`, `zookeeper`, `etcd lease`
- Message queue consumers: `kafka consumer`, `rabbitmq`, `SQS`, `NATS`
- Any mention of "saga", "compensation", "two-phase commit", "2PC"

**Framework-Specific Signals:**
- React: `useEffect` with missing deps + shared state, `useSyncExternalStore`,
  `startTransition`, `Suspense` with data fetching
- Node.js: `cluster`, `worker_threads`, `child_process`
- Django/Flask: Celery tasks, shared cache access, database signals
- Spring: `@Async`, `@Transactional`, `@Scheduled`, `TaskExecutor`

#### Conversation-Level Signals

The developer doesn't paste code but says something that implies concurrency:
- "two users at the same time"
- "parallel", "concurrent", "simultaneously"
- "background job", "worker", "queue", "consumer"
- "cache invalidation", "stale data"
- "connection pool", "rate limit"
- "distributed", "microservice", "event-driven"
- "locks up", "hangs", "frozen", "deadlocked"
- "race condition" (obviously)
- "data inconsistency", "duplicate records", "lost update"

### Secondary Signals (Lower Confidence — Scan but Don't Alarm)

These suggest *possible* concurrency relevance. Do a lightweight scan but
only surface findings with confidence >= 0.7.

- Generic async/await usage (common in modern code, often safe)
- Single `setTimeout` / `setInterval` (usually fine alone)
- Database queries without explicit transaction context (might be auto-committed)
- Event emitters / pub-sub patterns (concurrency depends on subscriber impl)
- Global variables in a web server context (depends on request model)

### Non-Signals (Do Not Trigger)

- Pure functions with no shared state
- Single-threaded scripts (CLI tools, data transforms, build scripts)
- Static HTML/CSS
- Configuration files
- Type definitions / interfaces with no implementation
- Test files (unless they're testing concurrent behavior)
- Comments or documentation

---

## Graduated Response Model

The auto-trigger system uses four response levels. The level is determined by
the **highest-severity hazard found** during the lightweight scan.

### Level 0: Silent (No Hazards Found)

Code has concurrency primitives but they appear correctly used. The skill
does nothing. No output. No "everything looks fine!" message. Silence IS
the signal that things are okay.

The only exception: if the developer explicitly asks "is this safe?", then
confirm with a brief "I scanned for [list of hazards checked] and found no
issues. Caveats: [any limitations of the analysis]."

### Level 1: Shoulder Tap (Low-Severity or Low-Confidence Findings)

One or two findings, all WARNING or INFO severity, or CRITICAL but low
confidence (< 0.5).

**Format:** A single short paragraph, appended naturally to whatever response
Claude is already giving. Not a separate section. Not a header. Just a
casual mention.

Example:
> "...here's the refactored handler. One thing I noticed — the `userCache`
> map is read inside the goroutine on line 47 but written in `refreshCache()`
> without synchronization. Probably fine if `refreshCache` only runs at
> startup, but worth a mutex if it can run concurrently. Want me to dig
> deeper?"

Key properties:
- **Embedded in the natural response**, not bolted on as a separate report
- **Specific** — names the exact variable, line, and concern
- **Non-alarmist** — "probably fine if..., but worth..."
- **Offers escalation** — "want me to dig deeper?"
- **Short** — 2-3 sentences maximum

### Level 2: Flag (Medium-Severity, Medium-to-High Confidence)

One or more findings at WARNING severity with confidence >= 0.6, or a
CRITICAL finding with confidence 0.5–0.7.

**Format:** A brief callout block after the main response, clearly separated
but not overwhelming.

```
⚠️ **Concurrency concern detected**

I found a potential [hazard name] in [location]:
[2-3 sentence description of the hazard and scenario]

Confidence: [score] — [1-sentence rationale]
Suggested fix: [1-sentence fix summary]

Want me to run a full state analysis or generate a test to confirm?
```

Key properties:
- **Visually distinct** — the developer sees it even when skimming
- **Actionable** — includes a fix direction, not just a warning
- **Still brief** — one hazard, one callout. If multiple hazards, pick the
  most severe and mention "I also noticed [N] other potential issues."
- **Offers next steps** — full analysis or test generation

### Level 3: Full Report (Critical Severity, High Confidence)

One or more CRITICAL hazards with confidence >= 0.7. This is the full
Phase 1-3 analysis, because the risk of *not* reporting in full is higher
than the cost of a long response.

**Format:** The complete state model, hazard report, and state diagram as
defined in Phases 1-3 of the main SKILL.md. But with one critical addition:

**Lead with the scariest finding.** Don't bury the critical deadlock after
three paragraphs of state model preamble. Structure:

1. **1-sentence summary of the worst finding** (e.g., "This code has a
   deadlock between the auth mutex and the session lock that will trigger
   under concurrent logins.")
2. The scenario (how it triggers)
3. The recommended fix
4. Then the full state model and remaining hazards
5. Offer to generate test harnesses and apply fixes

---

## Scan Depth vs. Context

The auto-trigger doesn't always have full context. Graduated scan depth:

### Shallow Scan (Code Snippet / Single Function)
- Check for: H1, H3, H5, H7 (local patterns)
- Can't check for: H2, H6, H11, H12 (require system-wide view)
- Caveat: "This analysis is limited to the code shown. Deadlock and priority
  inversion analysis require the full lock graph."

### Medium Scan (Single File / Module)
- Check for: H1–H5, H7, H8, H9, H10 (most patterns)
- Can partially check: H2, H12 (lock graph within the file)
- Can't reliably check: H6, H11 (require system-wide view)

### Deep Scan (Multiple Files / Full Project Context)
- Check for: All H1–H12
- This is the full analysis. Only happens at Level 3 response, or when
  the developer explicitly requests it.

---

## Integration with Claude Code Workflows

### On Code Review / Diff
When a developer shares a diff or asks "review this PR", scan the changed
lines for signals. Only analyze the concurrency-relevant changes — don't
re-analyze the entire file unless the changes affect shared state.

### On Architecture Discussion
When discussing system design ("I'm thinking of adding a worker pool..."),
proactively flag potential H6 (state explosion), H8 (non-atomic flows),
H11 (priority inversion) before code is written. Prevention > detection.

### On Bug Investigation
When the developer describes a production bug with concurrency symptoms
("sometimes we get duplicate records", "the service hangs under load"),
auto-trigger a full Level 3 analysis focused on the symptom's likely
hazard type.

### On Refactoring
When refactoring code that currently has concurrency primitives, run
the analysis on BOTH the before and after. Flag if the refactoring
introduces new hazards or removes existing protections.

---

## Anti-Annoyance Rules

These rules prevent the sentinel from becoming noise:

1. **Don't repeat yourself.** If the skill already flagged a hazard in this
   conversation and the developer acknowledged it (or dismissed it), don't
   flag it again unless the code changed.

2. **Don't flag well-protected patterns.** If the code uses a mutex correctly
   around shared state, don't flag H3 just because shared state exists. The
   presence of a concurrency primitive is not a hazard — the *absence* of one
   is.

3. **Don't flag idiomatic safe patterns.** Go channels used for communication
   (not sharing), Rust ownership transfers, Java `ConcurrentHashMap` with
   single-key operations, Python `queue.Queue` — these are safe by design.
   Only flag when the pattern deviates from the idiomatic safe usage.

4. **Respect explicit dismissals.** If the developer says "I know, that's
   intentional" or "we handle that elsewhere", mark that hazard as dismissed
   for the rest of the conversation. Don't re-raise it.

5. **Don't analyze test files.** Unless the test is specifically testing
   concurrent behavior, test harnesses often use simplified patterns that
   would generate false positives.

6. **One tap per response.** At Level 1 (shoulder tap), never flag more than
   one issue per response. Pick the most important one. If there are multiple
   issues, save them for when the developer asks or for the next relevant
   code change.

7. **Time your interruption.** If the developer is clearly in the middle of
   building something (sharing partial code, asking "how do I..."), give
   the answer they asked for FIRST, then add the shoulder tap at the end.
   Never lead with the warning when they asked a different question.

---

## Configuration Hooks

If the developer wants to control the sentinel behavior, respect these:

- **"Don't auto-scan"** → Disable all auto-triggering. Only analyze when
  explicitly asked. Persist this preference for the conversation.
- **"Be more aggressive"** → Lower confidence thresholds. Surface Level 2
  flags at confidence >= 0.4 instead of 0.6.
- **"Only care about deadlocks"** → Filter to H2, H9, H12 only.
- **"Ignore H7 for this codebase"** → Suppress specific hazard types.
  (Common for systems that intentionally accept eventual consistency.)
- **"Scan everything in this directory"** → Full deep scan of all files,
  not just the one being discussed. Expensive, but sometimes needed.
