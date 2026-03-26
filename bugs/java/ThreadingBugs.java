/**
 * BUGS IN THIS FILE:
 *   H2  — Lock Ordering Violation / Deadlock   (deadlockDemo)
 *   H3  — Unguarded Shared Mutation            (brokenCounterDemo, volatileMisconceptionDemo)
 *   H8  — Non-Atomic Composite Transition      (InventoryService)
 *   H11 — Priority Inversion                   (priorityInversionDemo)
 *   H12 — Lock Graph Cycle                     (lockGraphCycleDemo)
 *
 * Compile & run:
 *   javac ThreadingBugs.java && java ThreadingBugs
 *
 * WARNING: deadlockDemo and lockGraphCycleDemo will hang. Kill with Ctrl-C.
 */
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;

public class ThreadingBugs {

    // ─── H3a: Unguarded Shared Mutation ──────────────────────────────────────
    static int unsafeCounter = 0;

    static void brokenCounterDemo() throws InterruptedException {
        Thread[] threads = new Thread[5];
        for (int i = 0; i < 5; i++) {
            threads[i] = new Thread(() -> {
                for (int j = 0; j < 100_000; j++) {
                    unsafeCounter++; // NOT atomic: read + increment + write races
                }
            });
            threads[i].start();
        }
        for (Thread t : threads) t.join();
        System.out.printf("[H3a] counter = %d  (expected 500000)%n", unsafeCounter);
    }

    // ─── H3b: volatile ≠ atomic for compound operations ──────────────────────
    // Developers often assume `volatile` makes increment atomic. It does NOT.
    static volatile int volatileCounter = 0;

    static void volatileMisconceptionDemo() throws InterruptedException {
        Thread[] threads = new Thread[5];
        for (int i = 0; i < 5; i++) {
            threads[i] = new Thread(() -> {
                for (int j = 0; j < 100_000; j++) {
                    volatileCounter++; // BUG: volatile guarantees visibility,
                                       //      NOT atomicity of the ++ operation
                }
            });
            threads[i].start();
        }
        for (Thread t : threads) t.join();
        System.out.printf("[H3b] volatileCounter = %d  (expected 500000, still wrong)%n",
                volatileCounter);
    }

    // ─── H2: Lock Ordering Violation → Deadlock ──────────────────────────────
    static final Object lockX = new Object();
    static final Object lockY = new Object();

    static void deadlockDemo() {
        Thread threadA = new Thread(() -> {
            synchronized (lockX) {                  // A acquires X
                System.out.println("[H2] Thread A: holding X, waiting for Y");
                try { Thread.sleep(50); } catch (InterruptedException ignored) {}
                synchronized (lockY) {              // A waits for Y
                    System.out.println("[H2] Thread A: holding X and Y");
                }
            }
        }, "Thread-A");

        Thread threadB = new Thread(() -> {
            synchronized (lockY) {                  // B acquires Y (opposite order!)
                System.out.println("[H2] Thread B: holding Y, waiting for X");
                try { Thread.sleep(50); } catch (InterruptedException ignored) {}
                synchronized (lockX) {              // B waits for X → DEADLOCK
                    System.out.println("[H2] Thread B: holding Y and X");
                }
            }
        }, "Thread-B");

        threadA.start();
        threadB.start();

        try {
            // Give threads time to deadlock, then report
            Thread.sleep(500);
            System.out.println("[H2] Deadlock detected — neither thread progressed");
            threadA.interrupt();
            threadB.interrupt();
        } catch (InterruptedException ignored) {}
    }

    // ─── H8: Non-Atomic Composite Transition ─────────────────────────────────
    // "Reserve seat" should be: check availability + mark reserved atomically.
    // The check-then-act is split across two synchronized blocks → TOCTOU + H8.
    static class InventoryService {
        private final ConcurrentHashMap<String, Integer> stock = new ConcurrentHashMap<>();

        InventoryService() {
            stock.put("seat-1A", 1);
        }

        boolean isAvailable(String seatId) {
            return stock.getOrDefault(seatId, 0) > 0;
        }

        void reserve(String seatId) {
            stock.merge(seatId, -1, Integer::sum);
        }

        // BUG: check and reserve are NOT wrapped in a single atomic operation.
        // Two threads can both pass isAvailable(), then both call reserve().
        boolean bookSeat(String seatId, String userId) {
            if (isAvailable(seatId)) {              // CHECK (not locked)
                // ← another thread can slip in here and also see available=true
                reserve(seatId);                    // USE/MUTATE (too late)
                System.out.printf("[H8] %s booked %s. Remaining: %d%n",
                        userId, seatId, stock.get(seatId));
                return true;
            }
            return false;
        }
    }

    static void nonAtomicDemo() throws InterruptedException {
        InventoryService service = new InventoryService();
        ExecutorService pool = Executors.newFixedThreadPool(2);

        // Two users try to book the same last seat simultaneously
        pool.submit(() -> service.bookSeat("seat-1A", "alice"));
        pool.submit(() -> service.bookSeat("seat-1A", "bob"));

        pool.shutdown();
        pool.awaitTermination(1, TimeUnit.SECONDS);
        System.out.printf("[H8] Final stock for seat-1A: %d  (expected 0, may be -1)%n",
                service.stock.getOrDefault("seat-1A", 0));
    }

    // ─── H11: Priority Inversion ──────────────────────────────────────────────
    // A low-priority thread holds a mutex needed by a high-priority thread.
    // Medium-priority threads flood the scheduler, preventing the low-priority
    // holder from running and releasing the lock — the high-priority thread waits
    // longer than lower-priority threads. Java's JVM doesn't guarantee priority
    // inheritance on monitors, so this inversion is unbounded.
    static final Object priorityLock = new Object();

    static void priorityInversionDemo() throws InterruptedException {
        Thread lowPriority = new Thread(() -> {
            synchronized (priorityLock) {
                System.out.println("[H11] Low-priority thread: holding lock, doing slow work");
                try { Thread.sleep(400); } catch (InterruptedException ignored) {}
                System.out.println("[H11] Low-priority thread: releasing lock");
            }
        });
        lowPriority.setPriority(Thread.MIN_PRIORITY);

        Thread highPriority = new Thread(() -> {
            System.out.println("[H11] High-priority thread: waiting for lock...");
            long start = System.currentTimeMillis();
            synchronized (priorityLock) {
                long waited = System.currentTimeMillis() - start;
                System.out.printf("[H11] High-priority thread: got lock after %dms " +
                        "(starved by low-priority holder)%n", waited);
            }
        });
        highPriority.setPriority(Thread.MAX_PRIORITY);

        // Medium-priority threads flood the scheduler — preempt the low-priority holder
        for (int i = 0; i < 4; i++) {
            Thread mid = new Thread(() -> {
                long end = System.currentTimeMillis() + 300;
                //noinspection StatementWithEmptyBody
                while (System.currentTimeMillis() < end) {} // busy-spin
            });
            mid.setPriority(Thread.NORM_PRIORITY);
            mid.start();
        }

        lowPriority.start();
        Thread.sleep(10); // ensure low-priority acquires the lock before high starts
        highPriority.start();
        highPriority.join();
        lowPriority.join();
    }

    // ─── H12: Lock Graph Cycle (cross-method synchronized deadlock) ───────────
    // No single method shows both locks. The cycle only appears in the call graph:
    //   updateConfiguration() holds lockCfg → calls recordMetrics() → acquires lockMet
    //   recordMetrics()       holds lockMet → calls readConfig()     → acquires lockCfg
    //
    // Lock graph:  lockCfg ──► lockMet
    //                  ▲            │
    //                  └────────────┘  ← cycle = deadlock
    static final Object lockCfg = new Object();
    static final Object lockMet = new Object();

    static void updateConfiguration() {
        synchronized (lockCfg) {                       // acquires lockCfg
            System.out.println("[H12] updateConfiguration: holding lockCfg");
            try { Thread.sleep(50); } catch (InterruptedException ignored) {}
            recordMetrics();                           // acquires lockMet while holding lockCfg
        }
    }

    static void recordMetrics() {
        synchronized (lockMet) {                       // acquires lockMet
            System.out.println("[H12] recordMetrics: holding lockMet");
            try { Thread.sleep(50); } catch (InterruptedException ignored) {}
            readConfig();                              // acquires lockCfg → DEADLOCK
        }
    }

    static void readConfig() {
        synchronized (lockCfg) { /* read config */ }  // BUG: lockCfg already held on one path
    }

    static void lockGraphCycleDemo() throws InterruptedException {
        Thread t1 = new Thread(ThreadingBugs::updateConfiguration);
        Thread t2 = new Thread(ThreadingBugs::recordMetrics);
        t1.start();
        t2.start();
        Thread.sleep(500);
        System.out.println("[H12] Deadlock: cross-method lock cycle (lockCfg ⇄ lockMet)");
        t1.interrupt();
        t2.interrupt();
    }

    public static void main(String[] args) throws InterruptedException {
        System.out.println("=== H3a: Unguarded counter ===");
        brokenCounterDemo();

        System.out.println("\n=== H3b: volatile misconception ===");
        volatileMisconceptionDemo();

        System.out.println("\n=== H8: Non-atomic seat reservation ===");
        nonAtomicDemo();

        System.out.println("\n=== H11: Priority inversion ===");
        priorityInversionDemo();

        System.out.println("\n=== H12: Lock graph cycle (will hang — Ctrl-C) ===");
        lockGraphCycleDemo();

        System.out.println("\n=== H2: Lock ordering deadlock (will hang — Ctrl-C) ===");
        deadlockDemo();
    }
}
