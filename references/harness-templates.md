# Test Harness Templates

Detailed harness templates per hazard type, referenced from Phase 4.

## Design Principles (apply to all templates)

1. **Minimal** — < 50 lines. Strip everything not needed to trigger the hazard.
2. **Deterministic** — Use barriers, latches, or forced interleavings. Never
   rely on "run it 1000 times and hope." Flaky tests are worse than no tests.
3. **Assert on the broken invariant** — Not "it didn't crash." Assert the
   specific property that is violated: final value, error type, timing, resource count.
4. **Annotate the interleaving** — Comments show the exact sequence that
   triggers the hazard, keyed to the hazard ID.

---

## H1 — TOCTOU (Time-of-Check-to-Time-of-Use)

**Strategy:** Force Actor B to mutate the shared resource between Actor A's
check and Actor A's use. Use a barrier so the interleaving is guaranteed.

### Python
```python
import threading, os, tempfile, pytest

def test_h1_toctou():
    path = tempfile.mktemp()
    open(path, 'w').close()          # file exists

    check_done = threading.Event()
    delete_done = threading.Event()

    def victim():
        if os.path.exists(path):     # CHECK
            check_done.set()
            delete_done.wait()       # wait for B to delete
            try:
                with open(path) as f:  # USE — should raise
                    f.read()
                pytest.fail("Expected FileNotFoundError — TOCTOU not triggered")
            except FileNotFoundError:
                pass  # hazard confirmed

    def attacker():
        check_done.wait()
        os.remove(path)              # mutate between check and use
        delete_done.set()

    t1 = threading.Thread(target=victim)
    t2 = threading.Thread(target=attacker)
    t1.start(); t2.start()
    t1.join(); t2.join()
```

### Go
```go
func TestH1TOCTOU(t *testing.T) {
    f, _ := os.CreateTemp("", "toctou*")
    f.Close()
    path := f.Name()

    checkDone := make(chan struct{})
    deleteDone := make(chan struct{})

    go func() {
        if _, err := os.Stat(path); err == nil { // CHECK
            close(checkDone)
            <-deleteDone                           // wait for attacker
            if _, err := os.Open(path); err == nil { // USE
                t.Error("expected error — TOCTOU not triggered")
            }
            // err != nil → hazard confirmed
        }
    }()

    <-checkDone
    os.Remove(path) // mutate between check and use
    close(deleteDone)
}
```

### JavaScript (Node.js)
```javascript
const fs = require('fs');
const { promisify } = require('util');

test('H1: TOCTOU on file access', async () => {
  const path = '/tmp/toctou_test_' + Date.now();
  fs.writeFileSync(path, 'data');

  let checkPassed = false;
  const checkDone = new Promise(resolve => {
    // Simulate check
    if (fs.existsSync(path)) { checkPassed = true; resolve(); }
  });

  await checkDone;
  fs.unlinkSync(path);        // delete between check and use

  // USE — should fail
  expect(() => fs.readFileSync(path)).toThrow(); // hazard confirmed
  expect(checkPassed).toBe(true);
});
```

### Java
```java
@Test
void testH1TOCTOU() throws Exception {
    Path path = Files.createTempFile("toctou", ".tmp");
    CountDownLatch checkDone = new CountDownLatch(1);
    CountDownLatch deleteDone = new CountDownLatch(1);
    AtomicBoolean hazardConfirmed = new AtomicBoolean(false);

    Thread victim = new Thread(() -> {
        if (Files.exists(path)) {           // CHECK
            checkDone.countDown();
            deleteDone.await(1, SECONDS);
            try { Files.readString(path); } // USE
            catch (NoSuchFileException e) { hazardConfirmed.set(true); }
        }
    });

    Thread attacker = new Thread(() -> {
        checkDone.await(1, SECONDS);
        Files.deleteIfExists(path);         // mutate
        deleteDone.countDown();
    });

    victim.start(); attacker.start();
    victim.join(); attacker.join();
    assertTrue(hazardConfirmed.get(), "TOCTOU not triggered");
}
```

### Rust
```rust
#[test]
fn test_h1_toctou() {
    use std::{fs, sync::{Arc, Barrier}, thread};

    let path = "/tmp/toctou_test_rust";
    fs::write(path, b"data").unwrap();

    let barrier_check = Arc::new(Barrier::new(2));
    let barrier_delete = Arc::new(Barrier::new(2));
    let b1 = Arc::clone(&barrier_check);
    let b2 = Arc::clone(&barrier_delete);

    let attacker = thread::spawn(move || {
        b1.wait();               // wait for victim to check
        fs::remove_file(path).unwrap(); // delete
        b2.wait();
    });

    // CHECK
    assert!(fs::metadata(path).is_ok());
    barrier_check.wait();        // signal attacker
    barrier_delete.wait();       // wait for delete

    // USE — should fail
    assert!(fs::read(path).is_err(), "TOCTOU not triggered");
    attacker.join().unwrap();
}
```

---

## H2 / H12 — Deadlock (Lock Ordering Violation / Lock Graph Cycle)

**Strategy:** Force both actors to acquire their first lock, then try for the
second. Use `tryLock` with a timeout to detect deadlock without hanging the test.

### Python
```python
import threading, pytest

def test_h2_lock_ordering():
    lock_x = threading.Lock()
    lock_y = threading.Lock()
    a_holds_x = threading.Event()
    b_holds_y = threading.Event()
    result = {}

    def thread_a():
        with lock_x:
            a_holds_x.set()
            b_holds_y.wait(timeout=1)
            acquired = lock_y.acquire(timeout=0.5)  # tryLock with timeout
            result['a_got_y'] = acquired
            if acquired: lock_y.release()

    def thread_b():
        with lock_y:
            b_holds_y.set()
            a_holds_x.wait(timeout=1)
            acquired = lock_x.acquire(timeout=0.5)
            result['b_got_x'] = acquired
            if acquired: lock_x.release()

    ta = threading.Thread(target=thread_a)
    tb = threading.Thread(target=thread_b)
    ta.start(); tb.start()
    ta.join(2); tb.join(2)

    # At least one thread timed out = deadlock confirmed
    assert not (result.get('a_got_y') and result.get('b_got_x')), \
        "Both acquired — no deadlock detected (fix may have worked)"
```

### Go
```go
func TestH2LockOrdering(t *testing.T) {
    var muA, muB sync.Mutex
    aReady := make(chan struct{})
    bReady := make(chan struct{})

    tryLock := func(mu *sync.Mutex) bool {
        ch := make(chan bool, 1)
        go func() { mu.Lock(); ch <- true }()
        select {
        case <-ch: return true
        case <-time.After(300 * time.Millisecond): return false
        }
    }

    go func() {
        muA.Lock(); defer muA.Unlock()
        close(aReady); <-bReady
        if !tryLock(&muB) {
            t.Log("H2 confirmed: thread A timed out waiting for muB")
        }
    }()

    go func() {
        muB.Lock(); defer muB.Unlock()
        close(bReady); <-aReady
        if !tryLock(&muA) {
            t.Log("H2 confirmed: thread B timed out waiting for muA")
        }
    }()

    time.Sleep(600 * time.Millisecond) // let both threads run
}
```

### Java
```java
@Test
void testH2LockOrdering() throws Exception {
    ReentrantLock lockX = new ReentrantLock();
    ReentrantLock lockY = new ReentrantLock();
    CountDownLatch aHoldsX = new CountDownLatch(1);
    CountDownLatch bHoldsY = new CountDownLatch(1);
    AtomicBoolean deadlockDetected = new AtomicBoolean(false);

    Thread a = new Thread(() -> {
        lockX.lock();
        try {
            aHoldsX.countDown();
            bHoldsY.await(1, SECONDS);
            boolean got = lockY.tryLock(300, MILLISECONDS); // tryLock
            if (!got) deadlockDetected.set(true);
            else lockY.unlock();
        } finally { lockX.unlock(); }
    });

    Thread b = new Thread(() -> {
        lockY.lock();
        try {
            bHoldsY.countDown();
            aHoldsX.await(1, SECONDS);
            boolean got = lockX.tryLock(300, MILLISECONDS);
            if (!got) deadlockDetected.set(true);
            else lockX.unlock();
        } finally { lockY.unlock(); }
    });

    a.start(); b.start();
    a.join(2000); b.join(2000);
    assertTrue(deadlockDetected.get(), "No deadlock detected");
}
```

### Rust
```rust
#[test]
fn test_h2_lock_ordering() {
    use std::sync::{Arc, Mutex};
    use std::thread;
    use std::time::Duration;

    let lock_a = Arc::new(Mutex::new(()));
    let lock_b = Arc::new(Mutex::new(()));
    let (a1, b1) = (Arc::clone(&lock_a), Arc::clone(&lock_b));
    let (a2, b2) = (Arc::clone(&lock_a), Arc::clone(&lock_b));

    let t1 = thread::spawn(move || {
        let _a = a1.lock().unwrap();
        thread::sleep(Duration::from_millis(50)); // ensure t2 holds b
        // try_lock returns immediately — None = deadlock
        let got_b = b1.try_lock().is_ok();
        got_b
    });

    let t2 = thread::spawn(move || {
        let _b = b2.lock().unwrap();
        thread::sleep(Duration::from_millis(50));
        let got_a = a2.try_lock().is_ok();
        got_a
    });

    let t1_got = t1.join().unwrap();
    let t2_got = t2.join().unwrap();
    // At least one should have failed to acquire the second lock
    assert!(!(t1_got && t2_got), "No deadlock detected — both acquired both locks");
}
```

---

## H3 — Unguarded Shared Mutation

**Strategy:** N actors × M mutations. Assert final value == N × M + initial.
Failure is near-certain without protection. Simplest and most reliable harness.

### Python
```python
import threading

def test_h3_unguarded_counter():
    counter = {'value': 0}  # use dict so threads can mutate it

    def increment():
        for _ in range(10_000):
            counter['value'] += 1  # not atomic

    threads = [threading.Thread(target=increment) for _ in range(10)]
    for t in threads: t.start()
    for t in threads: t.join()

    assert counter['value'] == 100_000, \
        f"H3 confirmed: expected 100000, got {counter['value']} (data race)"
```

### Go
```go
func TestH3UnguardedCounter(t *testing.T) {
    var counter int
    var wg sync.WaitGroup
    for i := 0; i < 10; i++ {
        wg.Add(1)
        go func() {
            defer wg.Done()
            for j := 0; j < 10_000; j++ {
                counter++ // DATA RACE — detected by go test -race
            }
        }()
    }
    wg.Wait()
    if counter != 100_000 {
        t.Logf("H3 confirmed: expected 100000, got %d", counter)
    }
    // Run with: go test -race ./... to get race detector output
}
```

### Java
```java
@Test
void testH3UnguardedCounter() throws InterruptedException {
    int[] counter = {0};
    int THREADS = 10, OPS = 10_000;
    Thread[] threads = new Thread[THREADS];

    for (int i = 0; i < THREADS; i++) {
        threads[i] = new Thread(() -> {
            for (int j = 0; j < OPS; j++) counter[0]++; // not atomic
        });
        threads[i].start();
    }
    for (Thread t : threads) t.join();

    assertNotEquals(THREADS * OPS, counter[0],
        "Counter reached exactly expected value — race may not have manifested");
    // Expected: counter[0] < 100000 (lost updates due to H3)
}
```

---

## H4 — Missing Error/Terminal State

**Strategy:** Mock the external dependency to always fail. Assert the system
reaches a defined error state, not silence (None/null/swallowed exception).

### Python
```python
from unittest.mock import patch
import pytest

def test_h4_missing_error_state():
    # ↓ Replace with your actual module and function
    from your_module import your_fetch_function as fetch_data

    with patch('urllib.request.urlopen', side_effect=Exception("network down")):
        result = fetch_data("http://example.com")

    # Without fix: returns None silently — caller can't detect failure
    # With fix: should raise a specific exception or return typed error
    assert result is not None, \
        "H4 confirmed: fetch_data swallowed the error and returned None"
```

### Go
```go
func TestH4MissingErrorState(t *testing.T) {
    // Inject a failing HTTP client
    client := &http.Client{Transport: &alwaysFailTransport{}}
    result, err := fetchDataWithClient(client, "http://example.com")

    // Without fix: err == nil and result is zero value
    // With fix: err != nil, caller can handle it
    if err == nil {
        t.Errorf("H4 confirmed: error was swallowed, result=%v", result)
    }
}
```

### Rust
```rust
#[test]
#[should_panic(expected = "called `Result::unwrap()` on an `Err` value")]
fn test_h4_missing_error_state() {
    // Without fix: panics (confirms unmodelled terminal state)
    fetch_config("/nonexistent/path/config.toml");
    // With fix: returns Err(...) and this test should instead use:
    // assert!(fetch_config("/nonexistent/...").is_err());
}
```

---

## H7 — Stale State / Cache Incoherence

**Strategy:** Populate the cache, mutate the source of truth, re-read via
cache, assert the new value is reflected (or that staleness is bounded).

### Python
```python
def test_h7_stale_cache():
    cache = {}

    def get_permission(user_id, db):
        if user_id in cache:
            return cache[user_id]  # stale read
        val = db[user_id]
        cache[user_id] = val
        return val

    db = {'alice': {'isAdmin': True}}

    # First read — populates cache
    assert get_permission('alice', db)['isAdmin'] is True

    # DB revokes admin — cache is unaware
    db['alice']['isAdmin'] = False

    # Second read — should reflect revocation
    result = get_permission('alice', db)
    assert result['isAdmin'] is False, \
        f"H7 confirmed: cache returned stale isAdmin=True after revocation"
```

### JavaScript
```javascript
test('H7: stale permission cache', async () => {
  const db = { alice: { isAdmin: true } };
  const cache = new UserPermissionCache(db);

  const p1 = await cache.getPermissions('alice');
  expect(p1.isAdmin).toBe(true);

  // Revoke in DB
  db.alice.isAdmin = false;

  // Should reflect revocation — fails without TTL/invalidation
  const p2 = await cache.getPermissions('alice');
  expect(p2.isAdmin).toBe(false); // H7 confirmed if this fails
});
```

---

## H8 — Non-Atomic Composite Transition

**Strategy:** Inject failure after step 1 but before step 2. Assert the system
is in a consistent state — either both steps happened or neither.

### Python
```python
from unittest.mock import patch
import pytest

def test_h8_non_atomic_transfer():
    accounts = {'alice': 1000, 'bob': 500}
    initial_total = sum(accounts.values())

    def credit_that_raises(account, amount):
        raise RuntimeError("network failure mid-transfer")

    # ↓ Replace with your actual module path and transfer function
    with patch('your_module.credit', side_effect=credit_that_raises):
        try:
            transfer_money_broken('alice', 'bob', 200)  # ← replace with your function
        except RuntimeError:
            pass

    final_total = sum(accounts.values())
    assert final_total == initial_total, \
        f"H8 confirmed: money lost — total went from {initial_total} to {final_total}"
```

### Go
```go
func TestH8NonAtomicTransfer(t *testing.T) {
    alice := &Account{balance: 1000}
    bob := &Account{balance: 500}
    initialTotal := alice.balance + bob.balance

    // Inject failure between debit and credit
    err := transferWithFault(alice, bob, 200, /* failAfterDebit= */ true)
    assert.Error(t, err)

    finalTotal := alice.balance + bob.balance
    assert.Equal(t, initialTotal, finalTotal,
        "H8 confirmed: total changed — money lost or created")
}
```

### JavaScript
```javascript
test('H8: non-atomic order + charge', async () => {
  const initialOrderCount = orderId;

  // Mock charge to always fail
  jest.spyOn(global, 'chargeCard').mockRejectedValue(new Error('Card declined'));

  await expect(createOrderAndCharge('alice', 'widget', 29.99)).rejects.toThrow();

  // Without fix: order was created but not paid → ghost order
  // With fix: order should be rolled back or never created
  expect(orderId).toBe(initialOrderCount); // H8 confirmed if orderId increased
});
```

### Java
```java
@Test
void testH8NonAtomicBooking() throws InterruptedException {
    InventoryService service = new InventoryService();
    ExecutorService pool = Executors.newFixedThreadPool(2);
    AtomicInteger successCount = new AtomicInteger(0);

    // Two concurrent bookings of the last seat
    pool.submit(() -> { if (service.bookSeat("seat-1A", "alice")) successCount.incrementAndGet(); });
    pool.submit(() -> { if (service.bookSeat("seat-1A", "bob"))   successCount.incrementAndGet(); });
    pool.shutdown();
    pool.awaitTermination(2, SECONDS);

    // Without fix: both may succeed (successCount == 2, stock == -1)
    // With fix: exactly one succeeds (successCount == 1, stock == 0)
    assertTrue(service.stock.get("seat-1A") >= 0,
        "H8 confirmed: stock went negative — seat double-booked");
}
```

---

## H10 — Zombie State / Resource Leak

**Strategy:** Open resource, simulate ungraceful exit (no close, exception,
timeout). After a wait period, assert the resource was released.

### Python
```python
def test_h10_connection_leak():
    closed_count = [0]

    class TrackedConnection:
        def close(self):
            closed_count[0] += 1

    connections = []
    def fetch_user_tracked(user_id):
        conn = TrackedConnection()
        connections.append(conn)
        _ = f"SELECT * FROM users WHERE id={user_id}"
        return "result"
        # close() never called — leak

    for i in range(5):
        fetch_user_tracked(i)

    assert closed_count[0] == 5, \
        f"H10 confirmed: {5 - closed_count[0]} connection(s) leaked"
```

### Go
```go
func TestH10LeakedGoroutine(t *testing.T) {
    before := runtime.NumGoroutine()

    for i := 0; i < 10; i++ {
        leakedGoroutine() // each call leaks one goroutine
    }

    time.Sleep(100 * time.Millisecond) // allow goroutines to reach blocked state
    after := runtime.NumGoroutine()

    leaked := after - before
    assert.Equal(t, 0, leaked,
        fmt.Sprintf("H10 confirmed: %d goroutine(s) leaked", leaked))
}
```

### Java
```java
@Test
void testH10ResourceLeak() throws Exception {
    AtomicInteger closeCount = new AtomicInteger(0);
    int N = 5;

    for (int i = 0; i < N; i++) {
        // Simulates the leaking fetch_user function
        FakeConnection conn = new FakeConnection("db.prod") {
            @Override public void close() { closeCount.incrementAndGet(); }
        };
        conn.query("SELECT 1");
        // close() deliberately not called — simulating the bug
    }

    assertEquals(N, closeCount.get(),
        "H10 confirmed: " + (N - closeCount.get()) + " connection(s) not closed");
}
```

---

## H11 — Priority Inversion

**Strategy:** Low-priority actor acquires the shared resource. High-priority
actor waits. Medium-priority actors flood the scheduler. Measure how long the
high-priority actor waited — assert it is below an acceptable threshold.

### Python (thread pool starvation variant)
```python
import time
from concurrent.futures import ThreadPoolExecutor

def test_h11_pool_starvation():
    pool = ThreadPoolExecutor(max_workers=2)

    def slow_background():
        time.sleep(0.3)

    # Fill the pool
    bg = [pool.submit(slow_background) for _ in range(2)]
    time.sleep(0.01)  # ensure background tasks are running

    # Submit critical work
    start = time.time()
    future = pool.submit(lambda: "done")
    future.result()
    elapsed = time.time() - start

    # Without fix: waits ~0.3s behind background tasks
    # With fix (separate pool): waits < 0.05s
    assert elapsed < 0.05, \
        f"H11 confirmed: critical task waited {elapsed:.2f}s (pool starvation)"

    for f in bg: f.result()
    pool.shutdown()
```

### Java
```java
@Test
void testH11PriorityInversion() throws InterruptedException {
    Object lock = new Object();
    AtomicLong waitTime = new AtomicLong(0);
    CountDownLatch lowHolding = new CountDownLatch(1);

    Thread low = new Thread(() -> {
        synchronized (lock) {
            lowHolding.countDown();
            Thread.sleep(400);
        }
    });
    low.setPriority(Thread.MIN_PRIORITY);

    Thread high = new Thread(() -> {
        lowHolding.await(1, SECONDS);
        long start = System.currentTimeMillis();
        synchronized (lock) {
            waitTime.set(System.currentTimeMillis() - start);
        }
    });
    high.setPriority(Thread.MAX_PRIORITY);

    low.start();
    high.start();
    high.join(2000);

    // Without fix: high-priority thread waits ~400ms
    // With fix (separate resource): waits < 50ms
    assertTrue(waitTime.get() < 50,
        "H11 confirmed: high-priority thread waited " + waitTime.get() + "ms");
}
```

### JavaScript (event loop starvation variant)
```javascript
test('H11: microtask flooding starves I/O callback', async () => {
  const start = Date.now();
  let ioLatency = null;

  const criticalIO = new Promise(resolve =>
    setTimeout(() => { ioLatency = Date.now() - start; resolve(); }, 0)
  );

  // Flood microtask queue
  for (let i = 0; i < 50_000; i++) await Promise.resolve();

  await criticalIO;

  // Without fix: ioLatency >> 10ms (hundreds of ms)
  // With fix (Worker Thread or setImmediate batching): ioLatency < 10ms
  expect(ioLatency).toBeLessThan(10); // H11 confirmed if this fails
});
```

---

## Harness Output Format

When generating harnesses in Phase 4, use this format for each:

```
### Test Harness: H[N] — [Hazard Name]
**File:** test_h[n]_[short_description].[ext]
**Confidence this reproduces the bug:** [score]
**Expected behavior (without fix):** [what the failing assertion shows]
**Expected behavior (with fix):** [what the passing assertion shows]
**How to run:** [single command]
```

## Choosing the Right Template

| Hazard | Key assertion | Primary language fit |
|--------|--------------|---------------------|
| H1 TOCTOU | Error on USE after mutation | All |
| H2/H12 Deadlock | tryLock timeout fires | Java, Go, Rust |
| H3 Unguarded | final_value != N×M | All |
| H4 Missing error | Return is not None/zero/silent | All |
| H7 Stale cache | Re-read after DB mutation returns fresh value | JS, Python |
| H8 Non-atomic | Total invariant holds after mid-op failure | All |
| H10 Zombie | close_count == open_count OR goroutine count stable | All |
| H11 Priority | elapsed_time < threshold | Java, Python, JS |
