from django.db import models, transaction
from django.utils import timezone
from django.db.models import Sum, Q
from django.db.models.functions import Coalesce
from django.conf import settings


class LedgerEntry(models.Model):
    CREDIT = "CREDIT"
    DEBIT = "DEBIT"
    ENTRY_TYPES = [(CREDIT, "Credit"), (DEBIT, "Debit")]

    merchant = models.ForeignKey(
        "accounts.Merchant", on_delete=models.PROTECT, related_name="ledger_entries"
    )
    entry_type = models.CharField(max_length=6, choices=ENTRY_TYPES)
    # Always stored as a positive integer in paise; sign is determined by entry_type
    amount_paise = models.BigIntegerField()
    description = models.CharField(max_length=255, blank=True)
    # Links back to the payout that caused this debit/reversal credit
    payout = models.ForeignKey(
        "Payout", on_delete=models.SET_NULL, null=True, blank=True, related_name="ledger_entries"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["merchant", "created_at"])]

    def __str__(self):
        sign = "+" if self.entry_type == self.CREDIT else "-"
        return f"{sign}{self.amount_paise} paise ({self.merchant})"


class IdempotencyKey(models.Model):
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_COMPLETED = "completed"

    merchant = models.ForeignKey(
        "accounts.Merchant", on_delete=models.CASCADE, related_name="idempotency_keys"
    )
    key = models.CharField(max_length=255)
    status = models.CharField(max_length=20, default=STATUS_IN_PROGRESS)
    response_body = models.JSONField(null=True, blank=True)
    response_status = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("merchant", "key")]
        indexes = [models.Index(fields=["created_at"])]

    def is_expired(self):
        ttl = getattr(settings, "IDEMPOTENCY_KEY_TTL", 86400)
        return (timezone.now() - self.created_at).total_seconds() > ttl


class InvalidTransitionError(Exception):
    pass


class Payout(models.Model):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (PROCESSING, "Processing"),
        (COMPLETED, "Completed"),
        (FAILED, "Failed"),
    ]

    # valid next states for each current state
    VALID_TRANSITIONS = {
        PENDING: [PROCESSING],
        PROCESSING: [COMPLETED, FAILED],
        COMPLETED: [],
        FAILED: [],
    }

    merchant = models.ForeignKey(
        "accounts.Merchant", on_delete=models.PROTECT, related_name="payouts"
    )
    bank_account = models.ForeignKey(
        "accounts.BankAccount", on_delete=models.PROTECT, related_name="payouts"
    )
    amount_paise = models.BigIntegerField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING)
    attempts = models.IntegerField(default=0)
    last_attempted_at = models.DateTimeField(null=True, blank=True)
    failure_reason = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["merchant", "status"]),
            models.Index(fields=["status", "last_attempted_at"]),
        ]

    def __str__(self):
        return f"Payout#{self.pk} {self.amount_paise}p [{self.status}]"

    def transition_to(self, new_status, failure_reason="", save=True):
        """
        Enforces the state machine. Raises InvalidTransitionError for illegal moves.
        Called inside atomic blocks by the task layer; `save` lets callers batch fields.
        """
        allowed = self.VALID_TRANSITIONS.get(self.status, [])
        if new_status not in allowed:
            raise InvalidTransitionError(
                f"Cannot transition payout {self.pk} from '{self.status}' to '{new_status}'. "
                f"Allowed: {allowed}"
            )
        self.status = new_status
        if failure_reason:
            self.failure_reason = failure_reason
        if save:
            self.save(update_fields=["status", "failure_reason", "updated_at"])
        return self

    @classmethod
    def get_available_balance(cls, merchant):
        """
        Returns available balance in paise using a single DB-level aggregation.
        Intentionally NOT Python arithmetic on fetched rows.
        """
        result = LedgerEntry.objects.filter(merchant=merchant).aggregate(
            balance=Coalesce(
                Sum("amount_paise", filter=Q(entry_type=LedgerEntry.CREDIT)), 0
            )
            - Coalesce(
                Sum("amount_paise", filter=Q(entry_type=LedgerEntry.DEBIT)), 0
            )
        )
        return result["balance"] or 0

    @classmethod
    def get_held_balance(cls, merchant):
        """Sum of amounts currently held in pending/processing payouts (informational)."""
        result = Payout.objects.filter(
            merchant=merchant, status__in=[cls.PENDING, cls.PROCESSING]
        ).aggregate(held=Coalesce(Sum("amount_paise"), 0))
        return result["held"] or 0
