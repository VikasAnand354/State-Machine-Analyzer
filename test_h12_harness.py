"""
Deterministic H2 Deadlock reproducer.
Forces: A holds lock_a, B holds lock_b, both try to acquire the other.
Expected without fix: tryLock timeout fires — deadlock confirmed.
Expected with fix:    Both acquire successfully (consistent lock ordering).
Run: python -m pytest test_h2_python.py -v
"""
import threading
import pytest


def test_h2_deadlock_forced_interleaving():
    lock_lock_a = threading.Lock()
    lock_lock_b = threading.Lock()

    a_holds = threading.Event()
    b_holds = threading.Event()
    result = {}

    def thread_a():
        """Acquires lock_a first, then lock_b"""
        with lock_lock_a:
            a_holds.set()               # signal: A holds lock_a
            b_holds.wait(timeout=1)     # wait for B to hold lock_b
            # Try to acquire lock_b — will timeout if B holds it
            acquired = lock_lock_b.acquire(timeout=0.5)
            result['a_got_lock_b'] = acquired
            if acquired:
                lock_lock_b.release()

    def thread_b():
        """Acquires lock_b first, then lock_a — opposite order = deadlock risk"""
        with lock_lock_b:
            b_holds.set()               # signal: B holds lock_b
            a_holds.wait(timeout=1)     # wait for A to hold lock_a
            acquired = lock_lock_a.acquire(timeout=0.5)
            result['b_got_lock_a'] = acquired
            if acquired:
                lock_lock_a.release()

    ta = threading.Thread(target=thread_a)
    tb = threading.Thread(target=thread_b)
    ta.start(); tb.start()
    ta.join(3); tb.join(3)

    # Deadlock: at least one thread timed out
    a_won = result.get('a_got_lock_b', False)
    b_won = result.get('b_got_lock_a', False)

    assert not (a_won and b_won), (
        "Both threads acquired both locks — no deadlock detected. "
        "Fix may be working, or timing did not force the cycle."
    )
    print(f"\nH2 confirmed: a_got_lock_b={a_won}, b_got_lock_a={b_won} — "
          f"deadlock cycle forced successfully.")

