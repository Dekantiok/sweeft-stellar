"""Persisted Soroban event projections (filled by `sync_stellar`)."""

from django.db import models


class StellarListing(models.Model):
    external_id = models.PositiveIntegerField(unique=True)
    seller = models.CharField(max_length=56)
    price = models.BigIntegerField(help_text="Token base units (stroops for XLM)")
    quantity = models.PositiveIntegerField()
    quantity_remaining = models.PositiveIntegerField()
    status = models.CharField(max_length=16, default="Active")
    escrow_ids = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["external_id"]

    def __str__(self):
        return f"Listing #{self.external_id} ({self.status})"


class StellarEscrow(models.Model):
    external_id = models.PositiveIntegerField(unique=True)
    buyer = models.CharField(max_length=56)
    seller = models.CharField(max_length=56)
    amount = models.BigIntegerField(help_text="Token base units (stroops for XLM)")
    status = models.CharField(max_length=16, default="Funded")
    carrier_delivered = models.BooleanField(default=False)
    carrier_status = models.CharField(max_length=32, null=True, blank=True)
    verifiers = models.JSONField(default=list, blank=True, help_text="Verifier addresses that attested")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["external_id"]

    @property
    def verifier_count(self):
        return len(self.verifiers or [])

    def __str__(self):
        return f"Escrow #{self.external_id} ({self.status})"


class QuoteStash(models.Model):
    """A quote purchase envelope mid co-signing (buyer signed, awaiting seller).

    States: awaiting_seller (buyer signature only) -> ready (both
    signatures merged) -> submitted (sent to the network, tx_hash set).
    """

    AWAITING_SELLER = "awaiting_seller"
    READY = "ready"
    SUBMITTED = "submitted"

    buyer = models.CharField(max_length=56)
    seller = models.CharField(max_length=56)
    listing_id = models.PositiveIntegerField()
    quote_price = models.BigIntegerField(help_text="Token base units (stroops for XLM)")
    expires_at = models.PositiveBigIntegerField()
    xdr = models.TextField(help_text="Latest envelope XDR (signatures merged as they arrive)")
    state = models.CharField(max_length=20, default=AWAITING_SELLER)
    tx_hash = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"QuoteStash #{self.pk} listing={self.listing_id} state={self.state}"


class SyncState(models.Model):
    """Singleton cursor: last ledger fully folded into the projections."""

    last_ledger = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return f"sync cursor @ ledger {self.last_ledger}"
