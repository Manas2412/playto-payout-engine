"""
Background tasks for payout processing.

Two tasks run on a beat schedule:
  process_pending_payouts  — picks up PENDING payouts and advances them to PROCESSING,
                             then simulates bank settlement (70% success, 20% fail, 10% hang).
  retry_stuck_payouts      — finds payouts stuck in PROCESSING for > 30 s and re-runs them
                             with exponential backoff (max 3 attempts, then FAILED + fund return).

The fund-return on failure is done ATOMICALLY inside the same database transaction that
transitions the payout to FAILED, so there is no window where funds are lost.
"""

import random
import logging
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone
from django.conf import settings

from .models import Payout, LedgerEntry, InvalidTransitionError

logger = logging.getLogger(__name__)

STUCK_TIMEOUT = getattr(settings, "PAYOUT_STUCK_TIMEOUT_SECONDS", 30)
MAX_ATTEMPTS = getattr(settings, "PAYOUT_MAX_ATTEMPTS", 3)


def _simulate_bank_outcome() -> str:
    """Returns 'success', 'fail', or 'hang' with 70/20/10 distribution."""
    return random.choices(["success", "fail", "hang"], weights=[70, 20, 10])[0]


def _complete_payout(payout: Payout) -> None:
    """Transitions payout to COMPLETED. No ledger change needed — debit was already posted."""
    with transaction.atomic():
        fresh = Payout.objects.select_for_update().get(pk=payout.pk)
        fresh.transition_to(Payout.COMPLETED)
        logger.info("Payout %s completed.", fresh.pk)


def _fail_payout(payout: Payout, reason: str) -> None:
    """
    Transitions payout to FAILED and returns held funds to merchant — atomically.
    The credit entry and the status change happen in the same transaction so
    there is no intermediate state where funds are gone but the payout is not yet failed.
    """
    with transaction.atomic():
        fresh = Payout.objects.select_for_update().get(pk=payout.pk)
        # Guard: only transition if still in PROCESSING
        if fresh.status != Payout.PROCESSING:
            return
        fresh.transition_to(Payout.FAILED, failure_reason=reason, save=False)
        fresh.save(update_fields=["status", "failure_reason", "updated_at"])

        LedgerEntry.objects.create(
            merchant=fresh.merchant,
            entry_type=LedgerEntry.CREDIT,
            amount_paise=fresh.amount_paise,
            payout=fresh,
            description=f"Refund for failed payout #{fresh.pk}",
        )
        logger.info("Payout %s failed (%s). Funds returned.", fresh.pk, reason)


@shared_task(bind=True, name="apps.payouts.tasks.process_single_payout")
def process_single_payout(self, payout_id: int) -> None:
    """Processes one payout: move to PROCESSING then simulate settlement."""
    try:
        with transaction.atomic():
            payout = Payout.objects.select_for_update().get(pk=payout_id)
            if payout.status != Payout.PENDING:
                return  # already picked up by another worker
            payout.transition_to(Payout.PROCESSING, save=False)
            payout.attempts += 1
            payout.last_attempted_at = timezone.now()
            payout.save(update_fields=["status", "attempts", "last_attempted_at", "updated_at"])

        outcome = _simulate_bank_outcome()
        logger.info("Payout %s outcome: %s (attempt %s)", payout_id, outcome, payout.attempts)

        if outcome == "success":
            _complete_payout(payout)
        elif outcome == "fail":
            _fail_payout(payout, reason="Bank declined the transfer.")
        # "hang" — leave in PROCESSING; retry_stuck_payouts will handle it

    except Payout.DoesNotExist:
        logger.warning("process_single_payout: payout %s not found.", payout_id)
    except InvalidTransitionError as exc:
        logger.warning("process_single_payout: invalid transition for %s: %s", payout_id, exc)
    except Exception as exc:
        logger.exception("process_single_payout: unexpected error for payout %s", payout_id)
        raise


@shared_task(name="apps.payouts.tasks.process_pending_payouts")
def process_pending_payouts() -> None:
    """Beat task: dispatches a process_single_payout task for each PENDING payout."""
    pending_ids = list(
        Payout.objects.filter(status=Payout.PENDING).values_list("pk", flat=True)
    )
    if not pending_ids:
        return
    logger.info("Dispatching %s pending payouts.", len(pending_ids))
    for payout_id in pending_ids:
        process_single_payout.delay(payout_id)


@shared_task(name="apps.payouts.tasks.retry_stuck_payouts")
def retry_stuck_payouts() -> None:
    """
    Beat task: finds payouts stuck in PROCESSING for > STUCK_TIMEOUT seconds
    and either retries them (up to MAX_ATTEMPTS) or fails them permanently.

    Exponential backoff: wait = 2 ** attempt seconds before retrying.
    """
    cutoff = timezone.now() - timedelta(seconds=STUCK_TIMEOUT)
    stuck = Payout.objects.filter(
        status=Payout.PROCESSING,
        last_attempted_at__lt=cutoff,
    ).select_for_update(skip_locked=True)  # skip rows locked by other workers

    with transaction.atomic():
        for payout in stuck:
            if payout.attempts >= MAX_ATTEMPTS:
                _fail_payout(payout, reason="Max retry attempts exceeded.")
                continue

            # Exponential backoff: only retry if enough time has passed
            backoff_seconds = 2 ** payout.attempts
            if payout.last_attempted_at and (
                timezone.now() - payout.last_attempted_at
            ).total_seconds() < backoff_seconds:
                continue  # not time yet

            # Re-queue: set back to PENDING so process_single_payout picks it up
            # We can't go PROCESSING→PENDING via the state machine (illegal).
            # Instead we directly re-dispatch the processing step here.
            logger.info(
                "Retrying stuck payout %s (attempt %s/%s).",
                payout.pk,
                payout.attempts,
                MAX_ATTEMPTS,
            )
            payout.attempts += 1
            payout.last_attempted_at = timezone.now()
            payout.save(update_fields=["attempts", "last_attempted_at", "updated_at"])

            # Simulate retry outcome inline (still in PROCESSING state)
            outcome = _simulate_bank_outcome()
            if outcome == "success":
                payout.transition_to(Payout.COMPLETED)
                logger.info("Retry: payout %s completed.", payout.pk)
            elif outcome == "fail":
                _fail_payout(payout, reason="Bank declined on retry.")
            # "hang" → stays in PROCESSING, will be picked up next beat cycle
