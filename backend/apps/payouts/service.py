"""
Payout creation service.

The key invariants enforced here:
  1. Balance is computed with DB-level aggregation inside the same atomic block
     that holds a SELECT FOR UPDATE lock on the merchant row. This serialises
     all concurrent payout requests for the same merchant at the DB level —
     no two transactions can check-then-debit in parallel.
  2. Idempotency is enforced via a unique DB constraint on (merchant, key).
     We INSERT the key record at the top of the transaction; if a duplicate
     arrives while the first is in-flight (row exists, status=in_progress)
     we return 409. Once committed the cached response is returned directly.
"""

import logging
from django.db import transaction, IntegrityError
from django.db.models import Sum, Q
from django.db.models.functions import Coalesce

from apps.accounts.models import Merchant, BankAccount
from .models import Payout, LedgerEntry, IdempotencyKey
from .exceptions import InsufficientFundsError, RequestInFlightError, ExpiredIdempotencyKeyError
from .serializers import PayoutSerializer

logger = logging.getLogger(__name__)


def create_payout(merchant: Merchant, amount_paise: int, bank_account_id: int, idempotency_key: str):
    """
    Creates a payout atomically, enforcing balance check, concurrency safety,
    and idempotency.

    Returns (response_data: dict, http_status: int).
    """
    with transaction.atomic():
        # ── Step 1: Claim the idempotency key ──────────────────────────────────
        # We INSERT a new record; if the unique constraint fires we know this key
        # was already seen. We then SELECT FOR UPDATE to read its current status
        # safely, even if another request is mid-flight.
        try:
            idem = IdempotencyKey.objects.create(
                merchant=merchant,
                key=idempotency_key,
                status=IdempotencyKey.STATUS_IN_PROGRESS,
            )
        except IntegrityError:
            # Key already exists — re-enter with a row lock to read its status.
            # select_for_update() blocks if the first request hasn't committed yet.
            idem = (
                IdempotencyKey.objects.select_for_update()
                .get(merchant=merchant, key=idempotency_key)
            )
            if idem.is_expired():
                raise ExpiredIdempotencyKeyError("Idempotency key has expired.")
            if idem.status == IdempotencyKey.STATUS_COMPLETED:
                return idem.response_body, idem.response_status
            # status == in_progress means first request is still inside this
            # same transaction — the select_for_update above already waited for
            # it, so reaching here means it aborted without committing.
            raise RequestInFlightError("A request with this idempotency key is already in flight.")

        if idem.is_expired():
            raise ExpiredIdempotencyKeyError("Idempotency key has expired.")

        # ── Step 2: Lock the merchant row ─────────────────────────────────────
        # SELECT FOR UPDATE acquires a row-level exclusive lock. Any concurrent
        # transaction trying to lock the same merchant row must wait until this
        # transaction commits. This serialises the balance-check + debit pair.
        merchant_locked = Merchant.objects.select_for_update().get(pk=merchant.pk)

        # ── Step 3: Compute balance with DB aggregation (not Python math) ─────
        # All debits are created inside this same lock guard, so the sum is
        # consistent: no phantom debits can appear between the SUM and the INSERT.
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
            # Roll back — the idempotency record is also rolled back because
            # we are inside the same atomic() block. The key is free to retry.
            raise InsufficientFundsError(
                f"Insufficient funds: available {available_paise} paise, "
                f"requested {amount_paise} paise."
            )

        # ── Step 4: Create debit ledger entry + payout atomically ────────────
        bank_account = BankAccount.objects.get(pk=bank_account_id, merchant=merchant_locked)

        debit = LedgerEntry.objects.create(
            merchant=merchant_locked,
            entry_type=LedgerEntry.DEBIT,
            amount_paise=amount_paise,
            description=f"Payout hold",
        )

        payout = Payout.objects.create(
            merchant=merchant_locked,
            bank_account=bank_account,
            amount_paise=amount_paise,
            status=Payout.PENDING,
        )

        # Link the debit entry back to the payout for traceability
        debit.payout = payout
        debit.save(update_fields=["payout"])

        # ── Step 5: Cache the response on the idempotency record ─────────────
        response_data = PayoutSerializer(payout).data
        idem.response_body = response_data
        idem.response_status = 201
        idem.status = IdempotencyKey.STATUS_COMPLETED
        idem.save(update_fields=["response_body", "response_status", "status"])

        return response_data, 201
