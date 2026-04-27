from rest_framework import serializers
from .models import Payout, LedgerEntry
from apps.accounts.models import Merchant, BankAccount


class BankAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = BankAccount
        fields = ["id", "account_number", "ifsc_code", "account_holder_name", "is_primary"]


class MerchantSerializer(serializers.ModelSerializer):
    bank_accounts = BankAccountSerializer(many=True, read_only=True)

    class Meta:
        model = Merchant
        fields = ["id", "name", "email", "bank_accounts"]


class LedgerEntrySerializer(serializers.ModelSerializer):
    signed_amount_paise = serializers.SerializerMethodField()

    class Meta:
        model = LedgerEntry
        fields = [
            "id",
            "entry_type",
            "amount_paise",
            "signed_amount_paise",
            "description",
            "payout_id",
            "created_at",
        ]

    def get_signed_amount_paise(self, obj):
        return obj.amount_paise if obj.entry_type == LedgerEntry.CREDIT else -obj.amount_paise


class PayoutSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payout
        fields = [
            "id",
            "merchant_id",
            "bank_account_id",
            "amount_paise",
            "status",
            "attempts",
            "failure_reason",
            "created_at",
            "updated_at",
        ]


class CreatePayoutSerializer(serializers.Serializer):
    amount_paise = serializers.IntegerField(min_value=1)
    bank_account_id = serializers.IntegerField()

    def validate_amount_paise(self, value):
        if value <= 0:
            raise serializers.ValidationError("amount_paise must be positive.")
        return value

    def validate_bank_account_id(self, value):
        merchant = self.context.get("merchant")
        if not BankAccount.objects.filter(pk=value, merchant=merchant).exists():
            raise serializers.ValidationError("Bank account not found for this merchant.")
        return value


class MerchantDashboardSerializer(serializers.Serializer):
    merchant = MerchantSerializer()
    available_balance_paise = serializers.IntegerField()
    held_balance_paise = serializers.IntegerField()
    recent_entries = LedgerEntrySerializer(many=True)
    recent_payouts = PayoutSerializer(many=True)
