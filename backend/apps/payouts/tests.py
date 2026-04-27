"""
Two meaningful tests as required by the spec:
  1. Concurrency: two simultaneous 60-rupee payout requests against a 100-rupee balance.
     Exactly one must succeed; the other must be rejected with InsufficientFundsError.
  2. Idempotency: two calls with the same Idempotency-Key must return identical responses
     and must not create duplicate payouts.
"""

import uuid
import threading
from django.test import TestCase, TransactionTestCase
from django.db import connection

from apps.accounts.models import Merchant, BankAccount
from apps.payouts.models import Payout, LedgerEntry, IdempotencyKey
from apps.payouts.service import create_payout
from apps.payouts.exceptions import InsufficientFundsError, RequestInFlightError


def _seed_merchant(name="Test Merchant", balance_paise=10_000):
    """Creates a merchant with a bank account and an opening credit balance."""
    merchant = Merchant.objects.create(name=name, email=f"{name.lower().replace(' ', '')}@test.com")
    bank_account = BankAccount.objects.create(
        merchant=merchant,
        account_number="1234567890",
        ifsc_code="HDFC0001234",
        account_holder_name=name,
        is_primary=True,
    )
    LedgerEntry.objects.create(
        merchant=merchant,
        entry_type=LedgerEntry.CREDIT,
        amount_paise=balance_paise,
        description="Opening balance",
    )
    return merchant, bank_account


class ConcurrencyTest(TransactionTestCase):
    """
    Uses TransactionTestCase (not TestCase) because SELECT FOR UPDATE only works
    across real separate transactions; TestCase wraps everything in one transaction
    which defeats the locking test.
    """

    def test_two_concurrent_60_rupee_requests_against_100_rupee_balance(self):
        """
        Merchant has 10,000 paise (100 INR). Two threads simultaneously request
        6,000 paise (60 INR) payouts. Exactly one must succeed; the other must
        raise InsufficientFundsError.
        """
        merchant, bank_account = _seed_merchant(balance_paise=10_000)

        results = []
        errors = []
        barrier = threading.Barrier(2)  # synchronise both threads to fire at the same time

        def attempt_payout():
            barrier.wait()  # both threads reach this point before either proceeds
            try:
                data, http_status = create_payout(
                    merchant=merchant,
                    amount_paise=6_000,
                    bank_account_id=bank_account.pk,
                    idempotency_key=str(uuid.uuid4()),
                )
                results.append(("success", http_status))
            except InsufficientFundsError:
                results.append(("insufficient_funds", 422))
            except Exception as exc:
                errors.append(exc)

        t1 = threading.Thread(target=attempt_payout)
        t2 = threading.Thread(target=attempt_payout)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        self.assertEqual(len(errors), 0, f"Unexpected exceptions: {errors}")
        self.assertEqual(len(results), 2, "Expected exactly 2 outcomes.")

        successes = [r for r in results if r[0] == "success"]
        failures = [r for r in results if r[0] == "insufficient_funds"]

        self.assertEqual(len(successes), 1, f"Expected exactly 1 success, got: {results}")
        self.assertEqual(len(failures), 1, f"Expected exactly 1 failure, got: {results}")

        # Verify ledger invariant: balance = 10000 - 6000 = 4000
        balance = Payout.get_available_balance(merchant)
        self.assertEqual(balance, 4_000, f"Balance should be 4000 paise, got {balance}")

        # Only one payout should exist
        self.assertEqual(Payout.objects.filter(merchant=merchant).count(), 1)


class IdempotencyTest(TestCase):
    def test_same_key_returns_identical_response_no_duplicate_payout(self):
        """Two calls with the same Idempotency-Key must return identical responses
        and must not create more than one payout."""
        merchant, bank_account = _seed_merchant(balance_paise=20_000)
        key = str(uuid.uuid4())

        data1, status1 = create_payout(
            merchant=merchant,
            amount_paise=5_000,
            bank_account_id=bank_account.pk,
            idempotency_key=key,
        )
        data2, status2 = create_payout(
            merchant=merchant,
            amount_paise=5_000,
            bank_account_id=bank_account.pk,
            idempotency_key=key,
        )

        self.assertEqual(status1, 201)
        self.assertEqual(status2, 201)
        self.assertEqual(data1["id"], data2["id"], "Second call must return the same payout id.")
        self.assertEqual(
            Payout.objects.filter(merchant=merchant).count(),
            1,
            "Idempotent call must not create a second payout.",
        )

    def test_different_keys_create_separate_payouts(self):
        merchant, bank_account = _seed_merchant(balance_paise=20_000)

        create_payout(
            merchant=merchant,
            amount_paise=3_000,
            bank_account_id=bank_account.pk,
            idempotency_key=str(uuid.uuid4()),
        )
        create_payout(
            merchant=merchant,
            amount_paise=3_000,
            bank_account_id=bank_account.pk,
            idempotency_key=str(uuid.uuid4()),
        )

        self.assertEqual(Payout.objects.filter(merchant=merchant).count(), 2)

    def test_key_scoped_per_merchant(self):
        """The same key used by two different merchants must create two separate payouts."""
        merchant1, ba1 = _seed_merchant(name="Merchant One", balance_paise=20_000)
        merchant2, ba2 = _seed_merchant(name="Merchant Two", balance_paise=20_000)
        shared_key = str(uuid.uuid4())

        create_payout(merchant=merchant1, amount_paise=3_000, bank_account_id=ba1.pk, idempotency_key=shared_key)
        create_payout(merchant=merchant2, amount_paise=3_000, bank_account_id=ba2.pk, idempotency_key=shared_key)

        self.assertEqual(Payout.objects.count(), 2)


class StateMachineTest(TestCase):
    def test_illegal_transitions_are_rejected(self):
        merchant, bank_account = _seed_merchant(balance_paise=20_000)
        data, _ = create_payout(
            merchant=merchant,
            amount_paise=5_000,
            bank_account_id=bank_account.pk,
            idempotency_key=str(uuid.uuid4()),
        )
        payout = Payout.objects.get(pk=data["id"])

        # PENDING → COMPLETED is illegal (must go through PROCESSING)
        from apps.payouts.models import InvalidTransitionError
        with self.assertRaises(InvalidTransitionError):
            payout.transition_to(Payout.COMPLETED)

        # Move to PROCESSING first
        payout.transition_to(Payout.PROCESSING)

        # PROCESSING → PENDING is illegal
        with self.assertRaises(InvalidTransitionError):
            payout.transition_to(Payout.PENDING)

        # Transition to COMPLETED
        payout.transition_to(Payout.COMPLETED)

        # COMPLETED → anything is illegal
        with self.assertRaises(InvalidTransitionError):
            payout.transition_to(Payout.FAILED)
        with self.assertRaises(InvalidTransitionError):
            payout.transition_to(Payout.PENDING)

    def test_failed_payout_returns_funds_atomically(self):
        """When a payout fails, the credit reversal and status change are one DB transaction."""
        merchant, bank_account = _seed_merchant(balance_paise=10_000)
        data, _ = create_payout(
            merchant=merchant,
            amount_paise=7_000,
            bank_account_id=bank_account.pk,
            idempotency_key=str(uuid.uuid4()),
        )
        payout = Payout.objects.get(pk=data["id"])
        balance_after_hold = Payout.get_available_balance(merchant)
        self.assertEqual(balance_after_hold, 3_000)

        # Move to PROCESSING then FAIL via the task helper
        payout.transition_to(Payout.PROCESSING)
        from apps.payouts.tasks import _fail_payout
        _fail_payout(payout, reason="Test failure")

        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.FAILED)

        # Funds must be returned
        balance_after_fail = Payout.get_available_balance(merchant)
        self.assertEqual(balance_after_fail, 10_000)

    def test_ledger_invariant(self):
        """sum(credits) - sum(debits) must always equal the displayed available balance."""
        merchant, bank_account = _seed_merchant(balance_paise=50_000)

        create_payout(merchant=merchant, amount_paise=10_000, bank_account_id=bank_account.pk, idempotency_key=str(uuid.uuid4()))
        create_payout(merchant=merchant, amount_paise=5_000, bank_account_id=bank_account.pk, idempotency_key=str(uuid.uuid4()))

        from django.db.models import Sum, Q
        from django.db.models.functions import Coalesce
        agg = LedgerEntry.objects.filter(merchant=merchant).aggregate(
            credits=Coalesce(Sum("amount_paise", filter=Q(entry_type=LedgerEntry.CREDIT)), 0),
            debits=Coalesce(Sum("amount_paise", filter=Q(entry_type=LedgerEntry.DEBIT)), 0),
        )
        computed = agg["credits"] - agg["debits"]
        displayed = Payout.get_available_balance(merchant)
        self.assertEqual(computed, displayed, "Ledger invariant violated.")
