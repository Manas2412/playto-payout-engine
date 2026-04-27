"""
Management command: python manage.py seed

Creates 3 merchants with bank accounts and realistic credit histories.
Safe to run multiple times (idempotent via get_or_create).
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import Merchant, BankAccount
from apps.payouts.models import LedgerEntry


MERCHANTS = [
    {
        "name": "Arjun Design Studio",
        "email": "arjun@designstudio.in",
        "account_number": "50100234567890",
        "ifsc": "HDFC0001234",
        "credits": [
            (250_000, "Invoice #INV-001 from Acme Corp — USD 300"),
            (175_000, "Invoice #INV-002 from Beta Inc — USD 210"),
            (320_000, "Invoice #INV-003 from Gamma LLC — USD 384"),
        ],
    },
    {
        "name": "Priya Freelance Tech",
        "email": "priya@freelancetech.in",
        "account_number": "000105678901234",
        "ifsc": "ICIC0005678",
        "credits": [
            (500_000, "Project: E-commerce redesign — USD 600"),
            (125_000, "Consulting retainer — Aug 2025 — USD 150"),
            (200_000, "Bug bounty from StartupXYZ — USD 240"),
        ],
    },
    {
        "name": "Coastal Exports Pvt Ltd",
        "email": "accounts@coastalexports.in",
        "account_number": "123456789012345",
        "ifsc": "SBIN0009876",
        "credits": [
            (1_200_000, "Shipment #SHP-4421 — USD 1440"),
            (850_000, "Shipment #SHP-4422 — USD 1020"),
            (430_000, "Export commission — Q3 — USD 516"),
        ],
    },
]


class Command(BaseCommand):
    help = "Seed merchants with credit history for demo / testing."

    @transaction.atomic
    def handle(self, *args, **options):
        for data in MERCHANTS:
            merchant, created = Merchant.objects.get_or_create(
                email=data["email"],
                defaults={"name": data["name"]},
            )
            if created:
                self.stdout.write(self.style.SUCCESS(f"  Created merchant: {merchant.name}"))
            else:
                self.stdout.write(f"  Merchant already exists: {merchant.name}")

            bank_account, _ = BankAccount.objects.get_or_create(
                merchant=merchant,
                account_number=data["account_number"],
                defaults={
                    "ifsc_code": data["ifsc"],
                    "account_holder_name": merchant.name,
                    "is_primary": True,
                },
            )

            # Only add credits if none exist yet
            if not LedgerEntry.objects.filter(merchant=merchant).exists():
                for amount_paise, description in data["credits"]:
                    LedgerEntry.objects.create(
                        merchant=merchant,
                        entry_type=LedgerEntry.CREDIT,
                        amount_paise=amount_paise,
                        description=description,
                    )
                self.stdout.write(
                    f"    Added {len(data['credits'])} credit entries "
                    f"(total: {sum(c[0] for c in data['credits'])} paise)"
                )

        self.stdout.write(self.style.SUCCESS("\nSeed complete."))
