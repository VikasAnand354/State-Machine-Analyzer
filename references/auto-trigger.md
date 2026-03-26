# Auto-Trigger Reference

Rules for the Passive Sentinel mode. Read this before auto-triggering.

---

## Signal Detection Catalog

Scan any code the user shares for these signals. One match = auto-trigger.

### Tier A — High-signal (almost always worth scanning)

| Signal | Examples |
|--------|---------|
| Thread primitives | `threading.Thread`, `goroutine`, `Thread`, `std::thread::spawn` |
| Mutex / lock types | `Mutex`, `RLock`, `sync.Mutex`, `synchronized`, `Arc<Mutex<T>>`, `ReentrantLock` |
| Async shared state | `async/await` + any mutable variable outside local scope |
| Channels | `chan`, `make(chan`, `channel.send`, `mpsc::channel` |
| Atomic ops | `atomic.Add`, `AtomicInteger`, `Atomic`, `std::sync::atomic` |
| Fork / process | `multiprocessing`, `fork()`, `Process(` |

### Tier B — Medium-signal (scan if shared state is also visible)

| Signal | Examples |
|--------|---------|
| Thread pools | `ThreadPoolExecutor`, `ExecutorService`, `worker_threads`, `rayon` |
| Async frameworks | `asyncio.gather`, `Promise.all`, `tokio::spawn`, `CompletableFuture` |
| DB transactions | `FOR UPDATE`, `BEGIN TRANSACTION`, `SELECT ... LOCK IN SHARE MODE` |
| Message queues | `consumer.poll`, `channel.receive`, `queue.get`, `subscribe(` |
| Distributed locks | `redis.lock`, `zookeeper`, `etcd`, `consul.lock` |
| Event-driven | `EventEmitter`, `addEventListener` + shared state, `on(` + mutation |

### Tier C — Low-signal (only scan if Tier A/B also present)

| Signal | Examples |
|--------|---------|
| Global / shared vars | `global`, `static`, class-level fields accessed across methods |
| Caches | Any dict/map with TTL or without, used across requests |
| Singleton patterns | `instance = None` + lazy init, `getInstance()` |

### Non-signals (do NOT trigger)

- Pure functional code with no shared state
- Single-threaded scripts with no async
- Tests that mock all concurrency
- Code that only reads from shared immutable data
- Frontend CSS/HTML/template files

---

## Graduated Response Model

After detecting signals, run a lightweight hazard scan (Phase 1 state model +
Phase 2 hazard check, confidence >= 0.7 only). Then respond at the appropriate
level — do not jump straight to a full report unless the findings demand it.

### Level 0 — Silence

**Condition:** No hazards found with confidence >= 0.5, OR all hazards found
are INFO-level (H5 phantom states, H6 size warnings) with no data integrity risk.

**Action:** Say nothing about concurrency. Complete whatever the user asked for.

**Example finding that stays silent:** An enum with one unreachable variant (H5,
INFO) in otherwise clean concurrent code.

---

### Level 1 — Shoulder Tap

**Condition:** One or more WARNING-level hazards found (H4, H5 reachable,
H6, H7, H9) with confidence >= 0.6. No CRITICAL hazards.

**Format:** One sentence, inline with your main response. Do not use a callout
block. Do not list multiple issues — pick the most important one.

```
[Your main response to what they asked]

> Concurrency note: spotted a potential stale cache issue in `getPermissions()`
> — permissions are cached indefinitely with no TTL or invalidation hook.
```

**Rules:**
- Maximum 2 sentences
- Do not use hazard codes (H7) in the tap — use plain English
- Offer to elaborate only if it's a security boundary

---

### Level 2 — Flag

**Condition:** One or more CRITICAL hazards found with confidence >= 0.7,
OR multiple WARNING hazards (>= 3) in the same subsystem.

**Format:** A callout block after your main response. List findings concisely —
one line per hazard. No full state model, no Mermaid diagram unless asked.

```
[Your main response]

---
⚠️ **Concurrency hazards detected** — ran passive scan while reviewing this code.

| Severity | Finding | Where |
|---|---|---|
| CRITICAL | Unguarded shared mutation — `counter++` in 5 threads with no mutex | `increment()`, line 24 |
| WARNING  | Missing error state — network errors swallowed silently | `fetch_data()`, line 103 |

These may cause data corruption or stuck states under concurrent load.
Run `state-machine-analyzer` for the full analysis, test harnesses, and fixes.
---
```

**Rules:**
- Maximum 5 rows in the table
- If more than 5 findings, group by subsystem and show the highest-severity one per group
- Always end with the offer to run the full analysis

---

### Level 3 — Full Report

**Condition:** Any of the following:
- A CRITICAL hazard with confidence >= 0.85 involving data integrity (H8) or
  security (H7 at a security boundary, H1 in an auth check)
- A confirmed deadlock pattern (H2 or H12) with confidence >= 0.8
- Three or more CRITICAL hazards in the same file
- The user is actively working on the concurrency logic (edits to lock/mutex/
  async code in the current conversation)

**Action:** Run the full Phase 1–5 pipeline immediately. Do not ask for
permission — the severity warrants it. Lead with:

```
I noticed this code has critical concurrency hazards. Running full analysis
before [completing what they asked / addressing their question]:
```

Then produce the complete report, then address whatever they originally asked.

---

## Scan Depth Rules

Auto-trigger mode is **lighter than explicit invocation** to avoid slowing
down every response. Follow these depth limits:

| Phase | Auto-trigger (passive) | Explicit invocation |
|-------|------------------------|---------------------|
| Phase 1 (state model) | Extract only — no full model output unless Level 3 | Full output |
| Phase 2 (hazard check) | H1–H12 scan, confidence >= 0.7 only | All findings >= 0.2 |
| Phase 3 (report) | Level 0–2: abbreviated; Level 3: full | Full |
| Phase 4 (harnesses) | Level 3 only, HIGH confidence only | All >= 0.5 confidence |
| Phase 5 (resolution) | Level 3 only, Tier 1 auto-apply only | All tiers |

**Never** produce the full Mermaid state diagram in auto-trigger mode unless
the user is at Level 3 AND explicitly working on concurrency.

---

## Anti-Annoyance Rules

These rules prevent the skill from becoming noise. Violating them destroys trust.

### Rule 1 — One tap per session per subsystem

If you already gave a Level 1 shoulder tap about stale caching in this
conversation, do not tap again when the user shares another file with caching.
Escalate only if a new CRITICAL finding appears.

### Rule 2 — Never interrupt a debug session

If the user is in the middle of debugging a specific error (stack trace shared,
active back-and-forth), do not auto-trigger a concurrency scan. Finish helping
with their immediate problem first. If a concurrency issue is the root cause of
the error they're debugging, surface it as part of that answer — not as a
separate callout.

### Rule 3 — No double-reporting

If the user already explicitly ran the full analysis in this session (Mode 2),
do not re-flag the same hazards again when they share related code. Reference
the previous findings: "This code has the same TOCTOU pattern we identified
earlier in `checkAndDeductStock`."

### Rule 4 — Respect explicit dismissals

If the user responds to a shoulder tap with "I know" / "not relevant" / "we
handle that elsewhere" / "ignore that" — record it as dismissed and do not
raise that hazard class again in this session, even if you see it in new code.

### Rule 5 — Low confidence = silence

In auto-trigger mode, suppress all findings below 0.7 confidence. The user
didn't ask for a review — only surface things you're sure about.

### Rule 6 — Don't flag what the framework handles

If the user is using a framework that provably handles a hazard class (e.g.,
Akka actors for H3, database ORM with built-in transactions for H8, Rust's
ownership system for H3 in safe code), do not flag that hazard class. Treat
the framework guarantee as a protection mechanism.

---

## Configuration Hooks

Users can configure auto-trigger behaviour by adding a comment to their code
or CLAUDE.md:

```
# state-machine-analyzer: sensitivity=low     → only Level 3 triggers
# state-machine-analyzer: sensitivity=medium  → Level 2+ triggers (default)
# state-machine-analyzer: sensitivity=high    → Level 1+ triggers
# state-machine-analyzer: disable             → no auto-trigger in this file
# state-machine-analyzer: explicit-only       → no auto-trigger in this session
```

If `CLAUDE.md` contains `state-machine-analyzer: explicit-only`, treat all
code as Mode 2 only — never auto-trigger.

---

## Decision Flowchart

```
Code shared by user
        │
        ▼
Tier A/B/C signal present?
   │              │
  No             Yes
   │              │
Silence      Run lightweight scan
             (Phase 1 extract + Phase 2 >= 0.7)
                  │
         ┌────────┼────────────┐
         │        │            │
      No        WARNING     CRITICAL
    findings    only        present
         │        │            │
      Level 0  Level 1     ┌───┴────────────┐
      (silence) (tap)     Data     Deadlock  Multiple
                          integrity /security criticals
                               │
                           Level 3        Level 2
                           (full report)  (flag)
```
