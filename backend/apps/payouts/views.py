import uuid
import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.shortcuts import get_object_or_404

from apps.accounts.models import Merchant
from .models import Payout, LedgerEntry
from .serializers import (
    CreatePayoutSerializer,
    PayoutSerializer,
    LedgerEntrySerializer,
    MerchantSerializer,
)
from .service import create_payout
from .exceptions import InsufficientFundsError, RequestInFlightError, ExpiredIdempotencyKeyError

logger = logging.getLogger(__name__)


def _parse_idempotency_key(request):
    key = request.headers.get("Idempotency-Key", "").strip()
    if not key:
        return None, Response(
            {"error": "Idempotency-Key header is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        uuid.UUID(key)
    except ValueError:
        return None, Response(
            {"error": "Idempotency-Key must be a valid UUID."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return key, None


class MerchantListView(APIView):
    def get(self, request):
        merchants = Merchant.objects.prefetch_related("bank_accounts").all()
        return Response(MerchantSerializer(merchants, many=True).data)


class MerchantDashboardView(APIView):
    def get(self, request, merchant_id):
        merchant = get_object_or_404(Merchant, pk=merchant_id)

        available = Payout.get_available_balance(merchant)
        held = Payout.get_held_balance(merchant)

        recent_entries = (
            LedgerEntry.objects.filter(merchant=merchant)
            .select_related("payout")
            .order_by("-created_at")[:20]
        )
        recent_payouts = Payout.objects.filter(merchant=merchant).order_by("-created_at")[:20]

        return Response(
            {
                "merchant": MerchantSerializer(merchant).data,
                "available_balance_paise": available,
                "held_balance_paise": held,
                "recent_entries": LedgerEntrySerializer(recent_entries, many=True).data,
                "recent_payouts": PayoutSerializer(recent_payouts, many=True).data,
            }
        )


def _handle_payout_creation(merchant, request):
    idem_key, err = _parse_idempotency_key(request)
    if err:
        return err

    serializer = CreatePayoutSerializer(data=request.data, context={"merchant": merchant})
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    try:
        response_data, http_status = create_payout(
            merchant=merchant,
            amount_paise=serializer.validated_data["amount_paise"],
            bank_account_id=serializer.validated_data["bank_account_id"],
            idempotency_key=idem_key,
        )
        return Response(response_data, status=http_status)
    except InsufficientFundsError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
    except RequestInFlightError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_409_CONFLICT)
    except ExpiredIdempotencyKeyError as exc:
        return Response({"error": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
    except Exception:
        logger.exception("Unexpected error creating payout for merchant %s", merchant.pk)
        return Response({"error": "Internal server error."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class PayoutCreateView(APIView):
    """POST /api/v1/merchants/{merchant_id}/payouts/"""

    def post(self, request, merchant_id):
        merchant = get_object_or_404(Merchant, pk=merchant_id)
        return _handle_payout_creation(merchant, request)


class PayoutCreateGlobalView(APIView):
    """POST /api/v1/payouts/ — spec-compliant endpoint, merchant from X-Merchant-Id header."""

    def post(self, request):
        merchant_id = request.headers.get("X-Merchant-Id", "").strip()
        if not merchant_id:
            return Response(
                {"error": "X-Merchant-Id header is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        merchant = get_object_or_404(Merchant, pk=merchant_id)
        return _handle_payout_creation(merchant, request)


class PayoutListView(APIView):
    def get(self, request, merchant_id):
        merchant = get_object_or_404(Merchant, pk=merchant_id)
        payouts = Payout.objects.filter(merchant=merchant).order_by("-created_at")
        return Response(PayoutSerializer(payouts, many=True).data)


class PayoutDetailView(APIView):
    def get(self, request, merchant_id, payout_id):
        merchant = get_object_or_404(Merchant, pk=merchant_id)
        payout = get_object_or_404(Payout, pk=payout_id, merchant=merchant)
        return Response(PayoutSerializer(payout).data)
