from django.urls import path

from . import views

urlpatterns = [
    path("", views.home_page, name="home"),
    path("sell/", views.sell_page, name="sell"),
    path("listings/<int:listing_id>/", views.listing_page, name="listing_detail"),
    path("escrows/<int:escrow_id>/", views.escrow_page, name="escrow_detail_page"),
    path("stellar/health/", views.health, name="stellar_health"),
    path("stellar/projection/", views.projection, name="stellar_projection"),
    path("stellar/escrow/<int:escrow_id>/", views.escrow_detail, name="stellar_escrow"),
    path("api/stellar/prepare/", views.prepare_api, name="stellar_prepare"),
    path("api/stellar/submit/", views.submit_api, name="stellar_submit"),
    path("api/stellar/tx/<str:tx_hash>/", views.tx_status_api, name="stellar_tx_status"),
    path("api/stellar/quote-partial/", views.quote_partial_api, name="stellar_quote_partial"),
    path("api/stellar/quote-pending/", views.quote_pending_api, name="stellar_quote_pending"),
    path("api/stellar/quote-cosign/", views.quote_cosign_api, name="stellar_quote_cosign"),
    path("api/stellar/quote-submit/", views.quote_submit_api, name="stellar_quote_submit"),
]
