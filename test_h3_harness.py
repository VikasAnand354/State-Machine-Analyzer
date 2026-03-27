"""
Deterministic H3 Unguarded Shared Mutation reproducer.
Strategy: N threads each do an explicit read / sleep(0) / write sequence.
time.sleep(0) yields the GIL between the read and write, making the lost-update
race reliable in CPython (which would otherwise protect simple augmented
assignments via the GIL's bytecode-level granularity).

Expected without fix: counter < 10 * 500 (data race = lost writes)
Expected with fix:    counter == 10 * 500  (lock protects read-write pair)
Run: python -m pytest test_h3_python.py -v
"""
import threading


def test_h3_unguarded_shared_mutation():
    N_THREADS = 10
    N_OPS = 500
    EXPECTED = N_THREADS * N_OPS

    # Unprotected shared state
    shared = {'counter': 0}

    def increment():
        import time
        for _ in range(N_OPS):
            val = shared['counter']   # READ
            time.sleep(0)           # yield GIL — allows other threads to write between read and write
            shared['counter'] = val + 1  # WRITE — overwrites concurrent updates

    threads = [threading.Thread(target=increment) for _ in range(N_THREADS)]
    for t in threads: t.start()
    for t in threads: t.join()

    final = shared['counter']
    assert final == EXPECTED, (
        f"H3 CONFIRMED: Expected {EXPECTED}, got {final}. "
        f"Lost {EXPECTED - final} updates due to unguarded concurrent writes to 'counter'."
    )

