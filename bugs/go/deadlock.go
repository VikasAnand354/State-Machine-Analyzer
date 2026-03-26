// BUGS IN THIS FILE:
//   H2  — Lock Ordering Violation / Deadlock  (transferFunds)
//   H3  — Unguarded Shared Mutation           (brokenCounter)
//   H9  — Livelock / Spin                     (livelockWorkers)
//   H10 — Zombie Goroutine / Resource Leak    (leakedGoroutine)
//   H12 — Lock Graph Cycle                    (lockGraphCycleDemo)
//
// Run with: go run deadlock.go
// WARNING: livelockWorkers will spin forever — Ctrl-C to stop.
// WARNING: lockGraphCycleDemo will deadlock — it is commented out in main.

package main

import (
	"fmt"
	"math/rand"
	"sync"
	"time"
)

// ─── H3: Unguarded Shared Mutation ──────────────────────────────────────────
// The Go race detector will catch this: go run -race deadlock.go
var counter int // shared, no mutex

func brokenCounter() {
	var wg sync.WaitGroup
	for i := 0; i < 5; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for j := 0; j < 100_000; j++ {
				counter++ // DATA RACE: read-modify-write is not atomic
			}
		}()
	}
	wg.Wait()
	fmt.Printf("[H3] counter = %d  (expected 500000)\n", counter)
}

// ─── H2: Lock Ordering Violation → Deadlock ─────────────────────────────────
type Account struct {
	mu      sync.Mutex
	balance int
}

var accountA = &Account{balance: 1000}
var accountB = &Account{balance: 500}

func transferAtoB(amount int) {
	accountA.mu.Lock()   // locks A first
	defer accountA.mu.Unlock()
	time.Sleep(1 * time.Millisecond) // encourage interleaving
	accountB.mu.Lock()               // then B
	defer accountB.mu.Unlock()
	accountA.balance -= amount
	accountB.balance += amount
}

func transferBtoA(amount int) {
	accountB.mu.Lock()   // locks B first  ← opposite order!
	defer accountB.mu.Unlock()
	time.Sleep(1 * time.Millisecond)
	accountA.mu.Lock()  // then A          ← DEADLOCK with transferAtoB
	defer accountA.mu.Unlock()
	accountB.balance -= amount
	accountA.balance += amount
}

func transferFunds() {
	// Run both concurrently — will deadlock
	go transferAtoB(100)
	go transferBtoA(50)
	time.Sleep(100 * time.Millisecond)
	fmt.Printf("[H2] A=%d B=%d (may deadlock before printing)\n",
		accountA.balance, accountB.balance)
}

// ─── H9: Livelock ────────────────────────────────────────────────────────────
// Two workers each try to "be polite" and back off when they see the other
// working — but they always back off at the same time, so neither progresses.
func livelockWorkers() {
	workerAactive := true
	workerBactive := true
	var mu sync.Mutex

	worker := func(name string, myActive *bool, otherActive *bool) {
		for {
			mu.Lock()
			if *otherActive {
				fmt.Printf("[H9] %s: other is active, backing off\n", name)
				*myActive = false
				mu.Unlock()
				time.Sleep(time.Duration(rand.Intn(5)) * time.Millisecond)
				mu.Lock()
				*myActive = true
				mu.Unlock()
				continue
			}
			// "do work" — never actually reached because both always see the other active
			fmt.Printf("[H9] %s: doing work\n", name)
			mu.Unlock()
			return
		}
	}

	go worker("A", &workerAactive, &workerBactive)
	go worker("B", &workerBactive, &workerAactive)
	time.Sleep(200 * time.Millisecond) // will never finish
	fmt.Println("[H9] Livelock: neither worker made progress")
}

// ─── H10: Leaked Goroutine (Zombie State) ────────────────────────────────────
// The goroutine blocks forever on ch because the caller returns early.
func leakedGoroutine() {
	ch := make(chan int) // unbuffered

	go func() {
		result := expensiveWork()
		ch <- result // BUG: if caller already returned, nobody reads ch
		             // → goroutine is stuck here forever (zombie)
	}()

	// Simulate caller timing out and returning without draining ch
	time.Sleep(5 * time.Millisecond)
	fmt.Println("[H10] Caller returned — goroutine is now leaked (zombie)")
	// ch is never closed; goroutine leaks memory + goroutine stack
}

// ─── H12: Lock Graph Cycle (cross-function deadlock) ─────────────────────────
// The deadlock is invisible when reading any single function in isolation.
// Only by tracing the full call graph do you see the cycle:
//   muConfig → muMetrics  (updateConfig calls recordMetric)
//   muMetrics → muConfig  (recordMetric calls getConfigValue)
//
// Lock graph:  muConfig ──► muMetrics
//                  ▲              │
//                  └──────────────┘  ← cycle = deadlock

var (
	muConfig  sync.Mutex
	muMetrics sync.Mutex
)

// updateConfig holds muConfig, then calls recordMetric which acquires muMetrics.
func updateConfig(value string) {
	muConfig.Lock()
	defer muConfig.Unlock()
	fmt.Printf("[H12] updateConfig: holding muConfig, calling recordMetric\n")
	time.Sleep(10 * time.Millisecond) // encourage interleaving
	recordMetric("config_updated")    // acquires muMetrics while holding muConfig
}

// recordMetric holds muMetrics, then calls getConfigValue which acquires muConfig.
func recordMetric(event string) {
	muMetrics.Lock()
	defer muMetrics.Unlock()
	fmt.Printf("[H12] recordMetric: holding muMetrics, calling getConfigValue\n")
	time.Sleep(10 * time.Millisecond)
	_ = getConfigValue() // acquires muConfig while holding muMetrics → CYCLE
}

func getConfigValue() string {
	muConfig.Lock() // BUG: muConfig already held by updateConfig on one code path
	defer muConfig.Unlock()
	return "v1"
}

func lockGraphCycleDemo() {
	// Concurrent calls create the cycle:
	//   goroutine 1: updateConfig → recordMetric (muConfig held, waits for muMetrics)
	//   goroutine 2: recordMetric → getConfigValue (muMetrics held, waits for muConfig)
	go updateConfig("new-value")
	go recordMetric("startup")
	time.Sleep(200 * time.Millisecond)
	fmt.Println("[H12] Deadlock: cross-function lock cycle (muConfig ⇄ muMetrics)")
}

func expensiveWork() int {
	time.Sleep(50 * time.Millisecond)
	return 42
}

func main() {
	fmt.Println("=== H3: Data race on counter ===")
	brokenCounter()

	fmt.Println("\n=== H2: Potential deadlock in fund transfer ===")
	transferFunds()

	fmt.Println("\n=== H10: Leaked goroutine ===")
	leakedGoroutine()
	time.Sleep(10 * time.Millisecond)

	// Uncomment to see livelock (runs forever):
	// fmt.Println("\n=== H9: Livelock ===")
	// livelockWorkers()

	// Uncomment to see lock graph cycle deadlock (will hang):
	// fmt.Println("\n=== H12: Lock graph cycle ===")
	// lockGraphCycleDemo()
}
