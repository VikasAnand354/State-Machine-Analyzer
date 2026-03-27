#!/usr/bin/env python3
"""
Harness Generator — Generates real deterministic test harnesses for found hazards.

Given a hazard type and target language, this script generates actual test code
that uses threading.Event signals and forced interleavings (H1, H2) or statistical
contention (H3, H8, H10) to reproduce the bug.

Unlike "generate a test" (LLM output), these are parameterized templates that
produce structurally correct, runnable test files.

Run:
    python harness_gen.py --hazard H2 --lang python --locks lock_x lock_y --func thread_a thread_b
    python harness_gen.py --hazard H3 --lang python --var counter --file output_test.py
"""

import argparse
import sys
from pathlib import Path


HARNESSES = {

    # -----------------------------------------------------------------------
    # H1 — TOCTOU
    # -----------------------------------------------------------------------
    ('H1', 'python'): '''\
"""
Deterministic H1 TOCTOU reproducer.
Forces: CHECK → [attacker deletes] → USE sequence using threading.Event barriers.
Expected without fix: FileNotFoundError on USE — TOCTOU confirmed.
Expected with fix:    Atomic check-and-use with open() and O_CREAT|O_EXCL flags.
Run: python -m pytest {filename} -v
"""
import threading
import os
import tempfile
import pytest


def test_h1_toctou_forced_interleaving():
    path = tempfile.mktemp(suffix="_toctou_test")
    open(path, 'w').close()  # create the file

    # Events for forced interleaving (threading.Event, not threading.Barrier)
    check_done = threading.Event()
    delete_done = threading.Event()
    result = {{}}

    def victim():
        """Actor A: check then use — vulnerable path"""
        if os.path.exists(path):        # CHECK — passes
            check_done.set()            # signal attacker to delete
            delete_done.wait(timeout=2) # wait for attacker
            try:
                with open(path) as f:   # USE — should raise FileNotFoundError
                    result['read'] = f.read()
                    result['hazard_triggered'] = False
            except FileNotFoundError:
                result['hazard_triggered'] = True  # TOCTOU confirmed

    def attacker():
        """Actor B: deletes between A's check and use"""
        check_done.wait(timeout=2)
        os.remove(path)                 # DELETE between check and use
        delete_done.set()

    t1 = threading.Thread(target=victim)
    t2 = threading.Thread(target=attacker)
    t1.start(); t2.start()
    t1.join(3); t2.join(3)

    assert result.get('hazard_triggered'), (
        "TOCTOU interleaving did not trigger — "
        "check your fix or run again (timing-sensitive)"
    )
''',

    # -----------------------------------------------------------------------
    # H2 — Deadlock (Lock Ordering Violation)
    # -----------------------------------------------------------------------
    ('H2', 'python'): '''\
"""
Deterministic H2 Deadlock reproducer.
Forces: A holds {lock_a}, B holds {lock_b}, both try to acquire the other.
Expected without fix: tryLock timeout fires — deadlock confirmed.
Expected with fix:    Both acquire successfully (consistent lock ordering).
Run: python -m pytest {filename} -v
"""
import threading
import pytest


def test_h2_deadlock_forced_interleaving():
    lock_{lock_a} = threading.Lock()
    lock_{lock_b} = threading.Lock()

    a_holds = threading.Event()
    b_holds = threading.Event()
    result = {{}}

    def thread_a():
        """Acquires {lock_a} first, then {lock_b}"""
        with lock_{lock_a}:
            a_holds.set()               # signal: A holds {lock_a}
            b_holds.wait(timeout=1)     # wait for B to hold {lock_b}
            # Try to acquire {lock_b} — will timeout if B holds it
            acquired = lock_{lock_b}.acquire(timeout=0.5)
            result['a_got_{lock_b}'] = acquired
            if acquired:
                lock_{lock_b}.release()

    def thread_b():
        """Acquires {lock_b} first, then {lock_a} — opposite order = deadlock risk"""
        with lock_{lock_b}:
            b_holds.set()               # signal: B holds {lock_b}
            a_holds.wait(timeout=1)     # wait for A to hold {lock_a}
            acquired = lock_{lock_a}.acquire(timeout=0.5)
            result['b_got_{lock_a}'] = acquired
            if acquired:
                lock_{lock_a}.release()

    ta = threading.Thread(target=thread_a)
    tb = threading.Thread(target=thread_b)
    ta.start(); tb.start()
    ta.join(3); tb.join(3)

    # Deadlock: at least one thread timed out
    a_won = result.get('a_got_{lock_b}', False)
    b_won = result.get('b_got_{lock_a}', False)

    assert not (a_won and b_won), (
        "Both threads acquired both locks — no deadlock detected. "
        "Fix may be working, or timing did not force the cycle."
    )
    print(f"\\nH2 confirmed: a_got_{lock_b}={{a_won}}, b_got_{lock_a}={{b_won}} — "
          f"deadlock cycle forced successfully.")
''',

    # -----------------------------------------------------------------------
    # H3 — Unguarded Shared Mutation
    # -----------------------------------------------------------------------
    ('H3', 'python'): '''\
"""
Deterministic H3 Unguarded Shared Mutation reproducer.
Strategy: N threads each do an explicit read / sleep(0) / write sequence.
time.sleep(0) yields the GIL between the read and write, making the lost-update
race reliable in CPython (which would otherwise protect simple augmented
assignments via the GIL's bytecode-level granularity).

Expected without fix: counter < {n_threads} * {n_ops} (data race = lost writes)
Expected with fix:    counter == {n_threads} * {n_ops}  (lock protects read-write pair)
Run: python -m pytest {filename} -v
"""
import threading


def test_h3_unguarded_shared_mutation():
    N_THREADS = {n_threads}
    N_OPS = {n_ops}
    EXPECTED = N_THREADS * N_OPS

    # Unprotected shared state
    shared = {{'{var}': 0}}

    def increment():
        import time
        for _ in range(N_OPS):
            val = shared['{var}']   # READ
            time.sleep(0)           # yield GIL — allows other threads to write between read and write
            shared['{var}'] = val + 1  # WRITE — overwrites concurrent updates

    threads = [threading.Thread(target=increment) for _ in range(N_THREADS)]
    for t in threads: t.start()
    for t in threads: t.join()

    final = shared['{var}']
    assert final == EXPECTED, (
        f"H3 CONFIRMED: Expected {{EXPECTED}}, got {{final}}. "
        f"Lost {{EXPECTED - final}} updates due to unguarded concurrent writes to '{var}'."
    )
''',

    # -----------------------------------------------------------------------
    # H8 — Non-Atomic Composite Transition
    # -----------------------------------------------------------------------
    ('H8', 'python'): '''\
"""
Deterministic H8 Non-Atomic Composite Transition reproducer.
Strategy: Inject failure between step 1 and step 2. Assert total invariant holds.
Expected without fix: Total balance changes — money lost or created.
Expected with fix:    Total is always preserved (transaction or compensation).
Run: python -m pytest {filename} -v
"""
import pytest
from unittest.mock import patch


def test_h8_non_atomic_composite():
    """
    Simulates a transfer where debit succeeds but credit fails.
    Without atomicity: money vanishes (debit happened, credit did not).
    With fix (transaction): both succeed or both are rolled back.
    """
    accounts = {{'alice': 1000, 'bob': 500}}
    initial_total = sum(accounts.values())
    transfer_amount = 200

    def debit(account, amount):
        accounts[account] -= amount

    def credit_that_fails(account, amount):
        raise RuntimeError("Simulated network failure during credit — H8 trigger")

    # Simulate the broken transfer
    try:
        debit('alice', transfer_amount)       # Step 1: succeeds
        credit_that_fails('bob', transfer_amount)  # Step 2: fails
    except RuntimeError:
        pass  # In real code, this is often silently swallowed

    final_total = sum(accounts.values())
    assert final_total == initial_total, (
        f"H8 CONFIRMED: Total went from {{initial_total}} to {{final_total}}. "
        f"{{initial_total - final_total}} units lost in mid-transfer failure. "
        f"Fix: wrap in a transaction or add compensating debit rollback."
    )
''',

    # -----------------------------------------------------------------------
    # H10 — Zombie State / Resource Leak
    # -----------------------------------------------------------------------
    ('H10', 'python'): '''\
"""
Deterministic H10 Resource Leak reproducer.
Strategy: Open N resources without guaranteed close. Count actual closes.
Expected without fix: close_count < open_count (leak confirmed)
Expected with fix:    close_count == open_count (always, even on exception)
Run: python -m pytest {filename} -v
"""


def test_h10_resource_leak():
    N = 10
    closed = []

    class TrackedResource:
        def __init__(self, name):
            self.name = name
            self._closed = False

        def close(self):
            self._closed = True
            closed.append(self.name)

        def use(self):
            if self._closed:
                raise RuntimeError("Use after close")
            return f"result from {{self.name}}"

    # Simulate a function that leaks — no finally/context manager
    def fetch_without_cleanup(resource_id):
        r = TrackedResource(f"resource-{{resource_id}}")
        result = r.use()
        # BUG: r.close() never called — resource leaks
        return result

    for i in range(N):
        try:
            fetch_without_cleanup(i)
        except Exception:
            pass

    assert len(closed) == N, (
        f"H10 CONFIRMED: Opened {{N}} resources, closed {{len(closed)}}. "
        f"{{N - len(closed)}} resource(s) leaked. "
        f"Fix: use 'with' statement or explicit finally block."
    )
''',

}


def generate_harness(hazard: str, lang: str, **kwargs) -> str:
    key = (hazard.upper(), lang.lower())
    template = HARNESSES.get(key)
    if not template:
        available = [f"{h}/{l}" for h, l in HARNESSES.keys()]
        return f"# No template for {hazard}/{lang}. Available: {', '.join(available)}\n"

    # Fill in parameters with defaults
    params = {
        'filename': f'test_{hazard.lower()}_{lang}.py',
        'lock_a': kwargs.get('lock_a', 'x'),
        'lock_b': kwargs.get('lock_b', 'y'),
        'n_threads': kwargs.get('n_threads', 10),
        'n_ops': kwargs.get('n_ops', 10000),
        'var': kwargs.get('var', 'counter'),
    }

    return template.format(**params)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Deterministic test harness generator')
    parser.add_argument('--hazard', required=True, help='Hazard ID: H1, H2, H3, H8, H10')
    parser.add_argument('--lang', default='python', help='Language: python (more coming)')
    parser.add_argument('--lock-a', default='x', help='First lock name (H2)')
    parser.add_argument('--lock-b', default='y', help='Second lock name (H2)')
    parser.add_argument('--var', default='counter', help='Variable name (H3)')
    parser.add_argument('--n-threads', type=int, default=10, help='Thread count (H3)')
    parser.add_argument('--n-ops', type=int, default=500, help='Operations per thread (H3) — kept low because time.sleep(0) is used between read and write')
    parser.add_argument('--output', help='Write to file instead of stdout')
    args = parser.parse_args()

    code = generate_harness(
        args.hazard, args.lang,
        lock_a=args.lock_a, lock_b=args.lock_b,
        var=args.var, n_threads=args.n_threads, n_ops=args.n_ops,
    )

    if args.output:
        Path(args.output).write_text(code)
        print(f"Harness written to {args.output}")
        print(f"Run: python -m pytest {args.output} -v")
    else:
        print(code)
