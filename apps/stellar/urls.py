from django.urls import path

from . import views

urlpatterns = [
    path("stellar/health/", views.health, name="stellar_health"),
    path("stellar/projection/", views.projection, name="stellar_projection"),
    path("stellar/escrow/<int:escrow_id>/", views.escrow_detail, name="stellar_escrow"),
]
