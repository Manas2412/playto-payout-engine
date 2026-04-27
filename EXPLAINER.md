# EXPLAINER.md

Short, specific answers to the five questions.

---

## 1. The Ledger

**Paste your balance calculation query. Why did you model credits and debits this way?**

```python
# apps/payouts/models.py — Payout.get_available_balance()
result = LedgerEntry.objects.filter(merchant=merchant).aggregate(
    balance=Coalesce(
        Sum("amount_paise", filter=Q(entry_type=LedgerEntry.CREDIT)), 0
    )
    - Coalesce(
        Sum("amount_paise", filter=Q(entry_type=LedgerEntry.DEBIT)), 0
    )
)
return result["balance"] or 0
```

This translates to a single SQL statement:

```sql
SELECT
    COALESCE(SUM(amount_paise) FILTER (WHERE entry_type = 'CREDIT'), 0)
  - COALESCE(SUM(amount_paise) FILTER (WHERE entry_type = 'DEBIT'),  0)
FROM payouts_ledgerentry
WHERE merchant_id = %s;
```

**Why this model:**

I chose an append-only ledger (separate credit and debit rows, always positive `amount_paise`) for three reasons:

1. **Immutability.** You never update a money row — you append. This gives you a full audit trail. If a payout fails, we add a new CREDIT reversal rather than deleting the DEBIT. The history is always intact.
2. **DB-level correctness.** `COALESCE(SUM(...), 0)` handles the empty-table case without a Python `None` check. The entire balance is one atomic DB read — no fetching rows into Python and summing there, which would be stale by the time the sum is used.
3. **Invariant checkability.** The business invariant `sum(CREDIT) − sum(DEBIT) = available_balance` is trivially verifiable with a single query. We test this explicitly in `StateMachineTest.test_ledger_invariant`.

No `FloatField` anywhere. `amount_paise` is `BigIntegerField`. Paise are whole numbers; there is nothing to round.

---

## 2. The Lock

**Paste the exact code that prevents two concurrent payouts from overdrawing a balance. Explain what database primitive it relies on.**

```python
# apps/payouts/service.py — create_payout()

with transaction.atomic():
    # ... idempotency key claimed above ...

    # Acquire an exclusive row-level lock on the merchant row.
    merchant_locked = Merchant.objects.select_for_update().get(pk=merchant.pk)

    # Compute balance INSIDE the same transaction that holds the lock.
    agg = LedgerEntry.objects.filter(merchant=merchant_locked).aggregate(
        balance=Coalesce(
            Sum("amount_paise", filter=Q(entry_type=LedgerEntry.CREDIT)), 0
        )
        - Coalesce(
            Sum("amount_paise", filter=Q(entry_type=LedgerEntry.DEBIT)), 0
        )
    )
    available_paise = agg["balance"] or 0

    if available_paise < amount_paise:
        raise InsufficientFundsError(...)

    # DEBIT entry + Payout row created here, still inside the locked transaction.
    LedgerEntry.objects.create(entry_type=LedgerEntry.DEBIT, ...)
    Payout.objects.create(...)
```

**The DB primitive: `SELECT ... FOR UPDATE`**

`Merchant.objects.select_for_update()` emits `SELECT ... FOR UPDATE` on PostgreSQL. This acquires an exclusive row-level lock. A second concurrent transaction attempting `SELECT ... FOR UPDATE` on the *same merchant row* will **block** at the database level until the first transaction commits or rolls back.

The effect: transactions are serialised per-merchant. Transaction T2 cannot read the merchant row (let alone compute balance or write a debit) until T1 has committed. By the time T2 reads the balance, T1's DEBIT entry is already visible, so the balance is correct and the overdraw is impossible.

**Why not Python-level locking?** A threading lock would only work within a single process. Under gunicorn with multiple workers (or multiple Celery workers), each process has its own memory. Only the database can coordinate between them.

**Why lock the merchant row, not the ledger table?** Locking a whole table would serialize *all* merchants' payouts. Locking a single merchant row serialises only concurrent requests for that merchant — giving us per-merchant throughput rather than global serialization.

---

## 3. The Idempotency

**How does your system know it has seen a key before? What happens if the first request is in-flight when the second arrives?**

There is a `IdempotencyKey` table with a `UNIQUE` constraint on `(merchant_id, key)`. The lifecycle:

1. **First request**: `IdempotencyKey.objects.create(merchant, key, status="in_progress")` is called inside `transaction.atomic()`. The INSERT succeeds; the transaction proceeds to create the payout and DEBIT entry. At the very end, the record is updated: `status="completed", response_body={...}, response_status=201`. Everything — idempotency record, DEBIT entry, Payout row — commits as one unit.

2. **Duplicate request (after first committed)**: The `create()` raises `IntegrityError` (unique constraint violation). We catch it, do `select_for_update().get(...)` to re-read the row, find `status="completed"`, and return the cached `response_body` / `response_status` directly. No new payout is created.

3. **Duplicate request (first request still in-flight)**: The `create()` also raises `IntegrityError`. We `select_for_update().get(...)`. The `select_for_update` **blocks** because T1 still holds a lock on that row (it's inside the same `atomic()` block as the original INSERT). When T1 commits, T2 unblocks, reads `status="completed"`, and returns the cached response. When T1 aborts (rolls back), T2 unblocks, reads… nothing — the row was rolled back, so the `get()` raises `DoesNotExist`. This surfaces as a 500 in the current implementation; a production system would retry the `get()` once.

**Key scoping**: The unique constraint is `(merchant, key)` not just `(key)`. The same UUID used by two different merchants creates two independent records — this is tested in `IdempotencyTest.test_key_scoped_per_merchant`.

**Expiry**: `IdempotencyKey.is_expired()` checks `(now − created_at).total_seconds() > 86400`. Expired keys raise `ExpiredIdempotencyKeyError` → HTTP 422. Expired records could be pruned by a periodic Celery task (not implemented in this version).

---

## 4. The State Machine

**Where in the code is `failed→completed` blocked? Show the check.**

```python
# apps/payouts/models.py — Payout.transition_to()

VALID_TRANSITIONS = {
    PENDING:    [PROCESSING],
    PROCESSING: [COMPLETED, FAILED],
    COMPLETED:  [],          # terminal — no transitions allowed
    FAILED:     [],          # terminal — no transitions allowed
}

def transition_to(self, new_status, failure_reason="", save=True):
    allowed = self.VALID_TRANSITIONS.get(self.status, [])
    if new_status not in allowed:
        raise InvalidTransitionError(
            f"Cannot transition payout {self.pk} from '{self.status}' to '{new_status}'. "
            f"Allowed: {allowed}"
        )
    ...
```

`VALID_TRANSITIONS[FAILED] = []` — the empty list means *no* transition is allowed out of FAILED. `failed → completed`, `failed → pending`, `completed → anything` — all raise `InvalidTransitionError`. The task layer always calls `payout.transition_to(...)` rather than setting `payout.status` directly, so this check is the single enforcement point.

The test `StateMachineTest.test_illegal_transitions_are_rejected` exercises `PENDING → COMPLETED` (skip PROCESSING), `PROCESSING → PENDING` (backward), and `COMPLETED → FAILED` (terminal) and asserts all raise `InvalidTransitionError`.

---

## 5. The AI Audit

**One specific example where AI wrote subtly wrong code.**

**What AI initially gave me (balance check):**

```python
# WRONG — AI suggestion
def create_payout(merchant_id, amount_paise, ...):
    merchant = Merchant.objects.select_for_update().get(pk=merchant_id)
    # Fetch all entries and sum in Python
    entries = LedgerEntry.objects.filter(merchant=merchant)
    balance = sum(
        e.amount_paise if e.entry_type == "CREDIT" else -e.amount_paise
        for e in entries
    )
    if balance >= amount_paise:
        LedgerEntry.objects.create(entry_type="DEBIT", ...)
```

**What I caught:**

This has two bugs:

1. **Python-level aggregation on a live table is not atomic with the lock.** The `select_for_update()` locks the *merchant row*. It does NOT prevent other transactions from inserting new `LedgerEntry` rows for this merchant between the `filter()` and the `sum()`. A concurrent credit could arrive between those two lines and inflate our balance number. More importantly, a concurrent *debit* (from another payout request) that also did `select_for_update` on the merchant but committed before our `sum()` would not be reflected in our Python sum — we'd see the pre-debit balance and allow an overdraw.

2. **Missing `transaction.atomic()`** around the check-then-write pair. Even if the balance calculation were correct at the moment of reading, without an explicit transaction the database could run the SELECT and INSERT in separate implicit transactions, creating a classic TOCTOU race.

**What I replaced it with:**

```python
# CORRECT
with transaction.atomic():
    merchant_locked = Merchant.objects.select_for_update().get(pk=merchant.pk)
    agg = LedgerEntry.objects.filter(merchant=merchant_locked).aggregate(
        balance=Coalesce(
            Sum("amount_paise", filter=Q(entry_type=LedgerEntry.CREDIT)), 0
        )
        - Coalesce(
            Sum("amount_paise", filter=Q(entry_type=LedgerEntry.DEBIT)), 0
        )
    )
    available_paise = agg["balance"] or 0
    if available_paise < amount_paise:
        raise InsufficientFundsError(...)
    LedgerEntry.objects.create(entry_type=LedgerEntry.DEBIT, ...)
```

The DB-level `SUM` aggregation runs inside the same transaction that holds the merchant row lock. Any concurrent payout creation for the same merchant is blocked at the `SELECT ... FOR UPDATE` until this transaction commits. The balance is correct because it is computed under the lock, atomically with the debit write.
