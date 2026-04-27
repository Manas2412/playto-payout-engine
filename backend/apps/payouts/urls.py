from django.urls import path
from . import views

urlpatterns = [
    path("merchants/", views.MerchantListView.as_view(), name="merchant-list"),
    path("merchants/<int:merchant_id>/", views.MerchantDashboardView.as_view(), name="merchant-dashboard"),
    path("merchants/<int:merchant_id>/payouts/", views.PayoutCreateView.as_view(), name="payout-create"),
    path("merchants/<int:merchant_id>/payouts/list/", views.PayoutListView.as_view(), name="payout-list"),
    path("merchants/<int:merchant_id>/payouts/<int:payout_id>/", views.PayoutDetailView.as_view(), name="payout-detail"),
    # Convenience alias matching the spec: POST /api/v1/payouts (uses X-Merchant-Id header)
    path("payouts/", views.PayoutCreateGlobalView.as_view(), name="payout-create-global"),
]
