/// BUGS IN THIS FILE:
///   H2  — Deadlock via nested Mutex<T>      (nested_lock_deadlock)
///   H8  — Non-Atomic Composite Transition   (transfer_funds)
///   H10 — Resource Leak in async            (leaked_task)
///   H4  — Missing Error State               (fetch_config — unwrap() panics)
///   H12 — Lock Graph Cycle                  (lock_graph_cycle)
///
/// NOTE: Rust's ownership model prevents *data races* at compile time.
/// These examples show that logical concurrency bugs (deadlocks, non-atomic
/// composites, missing error states) still exist even in safe Rust.
///
/// Run with: cargo run  (or rustc concurrency_bugs.rs && ./concurrency_bugs)

use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

// ─── H2: Deadlock via nested Mutex ──────────────────────────────────────────
// Rust's type system prevents data races but NOT deadlocks.
fn nested_lock_deadlock() {
    let resource_a = Arc::new(Mutex::new(100i32));
    let resource_b = Arc::new(Mutex::new(200i32));

    let a1 = Arc::clone(&resource_a);
    let b1 = Arc::clone(&resource_b);

    let thread1 = thread::spawn(move || {
        let _a = a1.lock().unwrap();           // Thread 1 locks A
        println!("[H2] Thread 1: holding A, waiting for B");
        thread::sleep(Duration::from_millis(50));
        let _b = b1.lock().unwrap();           // Thread 1 waits for B → DEADLOCK
        println!("[H2] Thread 1: holding A and B");
    });

    let a2 = Arc::clone(&resource_a);
    let b2 = Arc::clone(&resource_b);

    let thread2 = thread::spawn(move || {
        let _b = b2.lock().unwrap();           // Thread 2 locks B (opposite order)
        println!("[H2] Thread 2: holding B, waiting for A");
        thread::sleep(Duration::from_millis(50));
        let _a = a2.lock().unwrap();           // Thread 2 waits for A → DEADLOCK
        println!("[H2] Thread 2: holding B and A");
    });

    // Both threads will deadlock — join will hang
    // In a real program this blocks forever; here we just show the pattern
    let _ = thread1.join();
    let _ = thread2.join();
}

// ─── H8: Non-Atomic Composite Transition ────────────────────────────────────
// Even with Mutex protection on each account individually, the two-step
// debit+credit is NOT atomic — another thread can observe an inconsistent state
// where money has left src but not yet arrived at dst.
fn transfer_funds(
    src: Arc<Mutex<i64>>,
    dst: Arc<Mutex<i64>>,
    amount: i64,
) -> Result<(), String> {
    {
        let mut src_bal = src.lock().map_err(|e| e.to_string())?;
        if *src_bal < amount {
            return Err("Insufficient funds".into());
        }
        *src_bal -= amount;
        // ← Lock on src released here. Another thread sees money gone from src
        //   but not yet in dst. Inconsistent intermediate state is observable.
    }
    // Simulate slow network/DB write between the two steps
    thread::sleep(Duration::from_millis(1));
    {
        let mut dst_bal = dst.lock().map_err(|e| e.to_string())?;
        *dst_bal += amount;
    }
    Ok(())
}

fn non_atomic_demo() {
    let alice = Arc::new(Mutex::new(1000i64));
    let bob   = Arc::new(Mutex::new(500i64));

    let a = Arc::clone(&alice);
    let b = Arc::clone(&bob);

    let handle = thread::spawn(move || {
        transfer_funds(a, b, 200).unwrap();
    });

    // While the transfer is in-flight another thread can observe alice=-200 bob=500
    thread::sleep(Duration::from_millis(1)); // peek during the gap
    let alice_mid = alice.lock().unwrap();
    println!("[H8] Mid-transfer: alice={} (should still be 1000 or 800, never both at once)", alice_mid);
    drop(alice_mid);

    handle.join().unwrap();
    println!("[H8] alice={} bob={}", alice.lock().unwrap(), bob.lock().unwrap());
}

// ─── H4: Missing Error/Terminal State (unwrap as hidden panic state) ─────────
// unwrap() is a trap door to a panic state that is never modelled or handled.
fn fetch_config(path: &str) -> String {
    std::fs::read_to_string(path).unwrap() // BUG: panics if file missing
    // The state machine has: idle → reading → done
    // But reading → panic is an unmodelled terminal state with no recovery edge.
}

fn missing_error_state_demo() {
    println!("[H4] Attempting to read nonexistent config...");
    // Will panic with: called `Result::unwrap()` on an `Err` value
    let _config = fetch_config("/nonexistent/config.toml");
}

// ─── H10: Resource leak in spawned thread ───────────────────────────────────
// The spawned thread holds a MutexGuard across a sleep.
// If the main thread panics or the guard is never released, other threads block.
fn leaked_guard_demo() {
    let data = Arc::new(Mutex::new(vec![1, 2, 3]));
    let d = Arc::clone(&data);

    thread::spawn(move || {
        let guard = d.lock().unwrap();
        println!("[H10] Thread holding lock, sleeping...");
        thread::sleep(Duration::from_secs(10)); // holds lock for 10s
        println!("[H10] Thread done: {:?}", *guard);
        // If this thread panics while sleeping, MutexGuard is dropped and
        // Mutex is poisoned — all future lock() calls return Err.
    });

    thread::sleep(Duration::from_millis(10));
    // This will block for ~10s waiting for the spawned thread to release the lock
    println!("[H10] Main thread trying to acquire lock (will block)...");
    // Uncommenting this will block: let _g = data.lock().unwrap();
}

// ─── H12: Lock Graph Cycle across function boundaries ───────────────────────
// Rust prevents data races but NOT logical deadlocks from lock ordering.
// The cycle is invisible in any single function — only the call graph reveals it:
//
//   update_config() holds config_lock → calls record_metric() → acquires metrics_lock
//   record_metric() holds metrics_lock → calls read_config()  → acquires config_lock
//
// Lock graph:  config_lock ──► metrics_lock
//                   ▲               │
//                   └───────────────┘  ← cycle = deadlock

fn update_config(config: Arc<Mutex<String>>, metrics: Arc<Mutex<Vec<String>>>) {
    let _cfg = config.lock().unwrap();           // acquires config_lock
    println!("[H12] update_config: holding config_lock, calling record_metric");
    thread::sleep(Duration::from_millis(50));
    record_metric(Arc::clone(&metrics), Arc::clone(&config)); // acquires metrics_lock while holding config_lock
}

fn record_metric(metrics: Arc<Mutex<Vec<String>>>, config: Arc<Mutex<String>>) {
    let _met = metrics.lock().unwrap();          // acquires metrics_lock
    println!("[H12] record_metric: holding metrics_lock, calling read_config");
    thread::sleep(Duration::from_millis(50));
    read_config(Arc::clone(&config));            // acquires config_lock → DEADLOCK
}

fn read_config(config: Arc<Mutex<String>>) {
    let _cfg = config.lock().unwrap();           // BUG: config_lock already held on one code path
    println!("[H12] read_config: holding config_lock");
}

fn lock_graph_cycle_demo() {
    let config  = Arc::new(Mutex::new("v1".to_string()));
    let metrics = Arc::new(Mutex::new(vec![]));

    let c1 = Arc::clone(&config);
    let m1 = Arc::clone(&metrics);
    let c2 = Arc::clone(&config);
    let m2 = Arc::clone(&metrics);

    // Thread 1: config_lock → metrics_lock (update_config → record_metric)
    let t1 = thread::spawn(move || update_config(c1, m1));
    // Thread 2: metrics_lock → config_lock (record_metric → read_config)
    let t2 = thread::spawn(move || record_metric(m2, c2));

    // Both threads deadlock — joins will hang
    let _ = t1.join();
    let _ = t2.join();
}

fn main() {
    println!("=== H8: Non-atomic fund transfer ===");
    non_atomic_demo();

    println!("\n=== H10: Leaked MutexGuard ===");
    leaked_guard_demo();

    // Uncomment ONE at a time — each will hang or panic:
    // println!("\n=== H4: Missing error state (will panic) ===");
    // missing_error_state_demo();

    // println!("\n=== H2: Nested mutex deadlock (will hang) ===");
    // nested_lock_deadlock();

    // println!("\n=== H12: Lock graph cycle deadlock (will hang) ===");
    // lock_graph_cycle_demo();

    println!("\nDone (H2 and H4 demos commented out to avoid hang/panic)");
}
