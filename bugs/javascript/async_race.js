/**
 * BUGS IN THIS FILE:
 *   H1  — TOCTOU in async/await        (checkAndDeductStock)
 *   H7  — Stale State / Cache          (UserPermissionCache)
 *   H8  — Non-Atomic Composite         (createOrderAndCharge)
 *   H5  — Phantom / Unhandled State    (OrderStatus.REFUNDED never handled)
 *   H11 — Priority Inversion           (microtask flooding starves I/O callbacks)
 *
 * Run with: node async_race.js
 */

'use strict';

// ─── H1: TOCTOU in async/await ───────────────────────────────────────────────
// Two concurrent requests both pass the stock check, then both deduct.
let stockLevel = 1; // only 1 item in stock

async function getStock(itemId) {
  // Simulates async DB read
  return stockLevel;
}

async function deductStock(itemId) {
  stockLevel -= 1; // simulates DB write
}

async function checkAndDeductStock(itemId, userId) {
  const stock = await getStock(itemId);  // CHECK ← yields here

  if (stock <= 0) {
    throw new Error('Out of stock');
  }

  // ← Another async request can run between the check and the deduct.
  //   Both see stock=1, both pass, both deduct → stockLevel goes to -1.
  await deductStock(itemId);             // USE (too late — state may have changed)
  console.log(`[H1] User ${userId} bought item. Stock now: ${stockLevel}`);
}

async function toctouDemo() {
  console.log('=== H1: TOCTOU — two concurrent purchases of last item ===');
  await Promise.all([
    checkAndDeductStock('widget', 'alice'),
    checkAndDeductStock('widget', 'bob'),
  ]);
  console.log(`[H1] Final stock: ${stockLevel}  (expected: 0, may be -1)`);
}


// ─── H7: Stale State / Cache Incoherence ────────────────────────────────────
class UserPermissionCache {
  constructor() {
    this.cache = {}; // { userId: { isAdmin, cachedAt } }
    // BUG: No TTL, no invalidation on role change.
    //      If a user's admin rights are revoked, this cache never updates.
  }

  async getPermissions(userId) {
    if (this.cache[userId]) {
      return this.cache[userId]; // stale forever after first fetch
    }
    const perms = await fetchPermissionsFromDB(userId);
    this.cache[userId] = perms;
    return perms;
  }
}

async function fetchPermissionsFromDB(userId) {
  // Simulate DB — on first call user is admin
  return { isAdmin: true, cachedAt: Date.now() };
}

async function stalePermDemo() {
  console.log('\n=== H7: Stale permission cache ===');
  const cache = new UserPermissionCache();
  const p1 = await cache.getPermissions('alice');
  console.log(`[H7] alice isAdmin=${p1.isAdmin}  (fetched from DB)`);

  // Imagine alice's admin rights were revoked in the DB here.
  // The cache has no way to know.

  const p2 = await cache.getPermissions('alice');
  console.log(`[H7] alice isAdmin=${p2.isAdmin}  (stale — should be false!)`);
}


// ─── H8: Non-Atomic Composite Transition ────────────────────────────────────
// createOrder and chargeCard are two separate steps with no saga/rollback.
let orderId = 0;

async function createOrder(userId, item) {
  orderId++;
  console.log(`[H8] Order ${orderId} created for ${userId}`);
  return orderId;
}

async function chargeCard(userId, amount) {
  // Simulate intermittent payment failure
  if (Math.random() < 0.5) throw new Error('Card declined');
  console.log(`[H8] Charged ${userId} $${amount}`);
}

async function createOrderAndCharge(userId, item, price) {
  const id = await createOrder(userId, item); // Step 1 — order created in DB
  // ← If chargeCard throws, the order exists but was never paid for.
  //   No compensating transaction (cancel order) is implemented.
  await chargeCard(userId, price);            // Step 2 — charge
  console.log(`[H8] Order ${id} complete`);
}

async function nonAtomicDemo() {
  console.log('\n=== H8: Non-atomic order + charge ===');
  try {
    await createOrderAndCharge('alice', 'widget', 29.99);
  } catch (e) {
    console.log(`[H8] Charge failed: ${e.message} — but order #${orderId} still exists in DB!`);
  }
}


// ─── H5: Phantom / Unhandled State ──────────────────────────────────────────
const OrderStatus = Object.freeze({
  PENDING:   'pending',
  PAID:      'paid',
  SHIPPED:   'shipped',
  REFUNDED:  'refunded', // ← BUG: defined but never set or handled anywhere
});

function handleOrderStatus(order) {
  switch (order.status) {
    case OrderStatus.PENDING:  return 'Awaiting payment';
    case OrderStatus.PAID:     return 'Processing shipment';
    case OrderStatus.SHIPPED:  return 'On the way';
    // REFUNDED is never handled → falls through to default silently
    default: return 'Unknown status';
  }
}

function phantomStateDemo() {
  console.log('\n=== H5: Phantom state REFUNDED ===');
  const order = { id: 1, status: 'refunded' };
  console.log(`[H5] Status: "${handleOrderStatus(order)}"  (expected: refund confirmation)`);
}


// ─── H11: Priority Inversion — Microtask Flooding ───────────────────────────
// In Node.js, microtasks (Promise callbacks, queueMicrotask) always drain
// completely before any I/O callbacks or setTimeout handlers run.
// Flooding the microtask queue starves time-sensitive I/O callbacks —
// functionally identical to priority inversion even though the event loop
// has no explicit priority system.

async function floodMicrotasks(count) {
  for (let i = 0; i < count; i++) {
    await Promise.resolve(); // each await re-queues in the microtask queue
  }
}

async function eventLoopInversionDemo() {
  console.log('\n=== H11: Event loop priority inversion via microtask flooding ===');
  const start = Date.now();

  // "Critical" I/O callback scheduled as a macrotask (setTimeout 0).
  // Should run almost immediately, but microtasks drain first.
  const criticalIO = new Promise(resolve =>
    setTimeout(() => {
      const waited = Date.now() - start;
      console.log(`[H11] Critical I/O callback ran after ${waited}ms`);
      console.log('[H11] (should be ~0ms; starved by microtask flood)');
      resolve();
    }, 0)
  );

  // Flood the microtask queue — runs entirely before the setTimeout fires.
  await floodMicrotasks(50_000);

  await criticalIO;
}


// ─── Run all demos ────────────────────────────────────────────────────────────
(async () => {
  await toctouDemo();
  await stalePermDemo();
  await nonAtomicDemo();
  phantomStateDemo();
  await eventLoopInversionDemo();
})();
