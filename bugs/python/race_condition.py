"""
BUGS IN THIS FILE:
  H3  — Unguarded Shared Mutation        (counter, shared_list)
  H1  — TOCTOU                           (file_exists check)
  H8  — Non-Atomic Composite             (transfer_money)
  H10 — Zombie State / Resource Leak     (connection never closed on error)
  H4  — Missing Error/Terminal State     (fetch_data swallows network errors silently)
  H11 — Priority Inversion               (thread pool starvation)

Run with: python race_condition.py
Expected: counter rarely equals 500000; data corruption in transfer_money.
"""

import threading
import time
import os

# ─── H3: Unguarded Shared Mutation ───────────────────────────────────────────
counter = 0          # shared, no lock
shared_list = []     # shared, no lock

def increment():
    global counter
    for _ in range(100_000):
        counter += 1   # NOT atomic — read-increment-write can interleave

def append_item(item):
    shared_list.append(item)   # list.append is GIL-protected for CPython,
                                # but compound ops on shared_list are not

def broken_counter_demo():
    threads = [threading.Thread(target=increment) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # Should be 500000 but rarely is
    print(f"[H3] Counter = {counter}  (expected 500000)")


# ─── H1: TOCTOU (Time-of-Check-to-Time-of-Use) ───────────────────────────────
def process_file(path: str):
    if os.path.exists(path):          # CHECK  ← another thread/process can
        time.sleep(0.001)             #          delete the file right here
        with open(path, "r") as f:   # USE   ← FileNotFoundError at runtime
            return f.read()
    return None


# ─── H8: Non-Atomic Composite Transition (money transfer) ────────────────────
accounts = {"alice": 1000, "bob": 500}
accounts_lock = threading.Lock()

def debit(account, amount):
    # Simulates slow DB write
    time.sleep(0.001)
    accounts[account] -= amount

def credit(account, amount):
    time.sleep(0.001)
    accounts[account] += amount

def transfer_money_broken(src, dst, amount):
    """BUG: debit and credit are NOT wrapped in a single atomic operation.
    If the process crashes between debit() and credit(), money vanishes."""
    debit(src, amount)    # Step 1 — src is debited
    # ← crash / exception here → money is lost forever
    credit(dst, amount)   # Step 2 — dst never credited


# ─── H10: Zombie State / Resource Leak ───────────────────────────────────────
class FakeConnection:
    def __init__(self, host):
        self.host = host
        self.open = True
        print(f"[H10] Connection to {host} OPENED")

    def query(self, sql):
        if not self.open:
            raise RuntimeError("Connection closed")
        return f"result of: {sql}"

    def close(self):
        self.open = False
        print(f"[H10] Connection to {self.host} CLOSED")

def fetch_user(user_id: int):
    conn = FakeConnection("db.prod")
    result = conn.query(f"SELECT * FROM users WHERE id={user_id}")
    # BUG: conn.close() is never called if query() raises or function returns early
    return result
    # conn leaks here — no finally, no context manager


# ─── H4: Missing Error/Terminal State ────────────────────────────────────────
import urllib.request

def fetch_data(url: str):
    """State machine: idle → fetching → done
    BUG: fetching → error transition is swallowed; caller can't tell it failed."""
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:
            return resp.read()
    except Exception:
        pass   # ← error state silently discarded; returns None with no signal


# ─── H11: Priority Inversion / Thread Pool Starvation ────────────────────────
# A fixed-size pool serves both critical and background work.
# Background tasks fill the pool; critical tasks queue behind them —
# functionally identical to priority inversion even without explicit priorities.
from concurrent.futures import ThreadPoolExecutor

_pool = ThreadPoolExecutor(max_workers=2)   # small pool to make starvation obvious

def background_task(n):
    """Low-priority batch work — holds a pool thread for a long time."""
    time.sleep(0.3)
    return f"background-{n}"

def critical_task():
    """High-priority user-facing work — needs a pool thread immediately."""
    return "critical-result"

def priority_inversion_demo():
    # Submit background tasks first — they fill the two available threads
    bg_futures = [_pool.submit(background_task, i) for i in range(2)]
    time.sleep(0.01)   # ensure background tasks have started and hold the threads

    # Critical task arrives — pool is full, queues behind low-priority work
    start = time.time()
    future = _pool.submit(critical_task)
    future.result()
    elapsed = time.time() - start

    print(f"[H11] Critical task waited {elapsed:.2f}s behind background tasks")
    print("[H11] Pool starvation = priority inversion without explicit priorities")
    for f in bg_futures:
        f.result()


if __name__ == "__main__":
    print("=== H3: Race condition on counter ===")
    broken_counter_demo()

    print("\n=== H8: Non-atomic money transfer ===")
    try:
        transfer_money_broken("alice", "bob", 200)
        print(f"alice={accounts['alice']}, bob={accounts['bob']}")
    except Exception as e:
        print(f"Transfer crashed mid-way: {e}")

    print("\n=== H10: Leaked connection ===")
    fetch_user(42)
    print("(connection was never closed)")

    print("\n=== H11: Thread pool priority inversion ===")
    priority_inversion_demo()
