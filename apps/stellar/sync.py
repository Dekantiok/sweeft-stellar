"""Fold Soroban contract events into DB projections (idempotent sync).

One transaction per run: seed an in-memory Projection from the DB, fetch
events after the cursor, apply them, upsert every row, and advance the
cursor — all atomically. A crash rolls everything back, so replaying the
same events can never double-decrement quantities or double-count
verifiers. The cursor only advances to the highest event ledger seen
(it does not advance on empty fetches), which is conservative and safe.
"""

from django.db import transaction

from integrations.stellar.client import (
    get_config,
    rpc_contract_events_paginated,
    rpc_health,
)
from integrations.stellar.indexer import Projection, decode_event

from .models import StellarEscrow, StellarListing, SyncState


def _seed_projection() -> Projection:
    projection = Projection()
    for row in StellarListing.objects.all():
        projection.listings[row.external_id] = {
            "id": row.external_id,
            "seller": row.seller,
            "price": row.price,
            "quantity": row.quantity,
            "quantity_remaining": row.quantity_remaining,
            "status": row.status,
            "escrow_ids": list(row.escrow_ids or []),
        }
    for row in StellarEscrow.objects.all():
        projection.escrows[row.external_id] = {
            "id": row.external_id,
            "buyer": row.buyer,
            "seller": row.seller,
            "amount": row.amount,
            "status": row.status,
            "carrier_delivered": row.carrier_delivered,
            "carrier_status": row.carrier_status,
            "evidence_attested": False,
            "verifiers": list(row.verifiers or []),
        }
    return projection


def sync_projection(start_ledger=None, page_limit=200) -> dict:
    cfg = get_config()
    with transaction.atomic():
        state = SyncState.get_solo()
        if start_ledger is None:
            if state.last_ledger:
                start_ledger = state.last_ledger + 1
            else:
                start_ledger = int(rpc_health(cfg).get("oldest_ledger") or 0)
        events = rpc_contract_events_paginated(
            start_ledger=start_ledger, page_limit=page_limit, config=cfg
        )
        decoded = [decode_event(e) for e in events]
        decoded.sort(key=lambda d: (d["ledger"], str(d.get("id") or "")))
        projection = _seed_projection().apply_all(decoded)

        for item in projection.listings.values():
            StellarListing.objects.update_or_create(
                external_id=item["id"],
                defaults={
                    "seller": item["seller"],
                    "price": item["price"],
                    "quantity": item["quantity"],
                    "quantity_remaining": item.get("quantity_remaining", item["quantity"]),
                    "status": item["status"],
                    "escrow_ids": item.get("escrow_ids", []),
                },
            )
        for item in projection.escrows.values():
            StellarEscrow.objects.update_or_create(
                external_id=item["id"],
                defaults={
                    "buyer": item["buyer"],
                    "seller": item["seller"],
                    "amount": item["amount"],
                    "status": item["status"],
                    "carrier_delivered": bool(item.get("carrier_delivered")),
                    "carrier_status": item.get("carrier_status"),
                    "verifiers": item.get("verifiers", []),
                },
            )
        if decoded:
            state.last_ledger = max(state.last_ledger, max(d["ledger"] for d in decoded))
            state.save(update_fields=["last_ledger", "updated_at"])
        return {
            "start_ledger": start_ledger,
            "events": len(decoded),
            "listings": len(projection.listings),
            "escrows": len(projection.escrows),
            "cursor": state.last_ledger,
        }


def reset_projection() -> None:
    with transaction.atomic():
        StellarListing.objects.all().delete()
        StellarEscrow.objects.all().delete()
        state = SyncState.get_solo()
        state.last_ledger = 0
        state.save(update_fields=["last_ledger", "updated_at"])
