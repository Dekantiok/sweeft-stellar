"""Soroban event → Sweeft projection (the Stellar indexer core).

Port of the qorechain indexer's job (see integrations/qorechain/events.py on
the baseline tag): consume contract events in ledger order and fold them
into listing/escrow projections the Django app can render without chain
reads per request.

Event shapes emitted by SweeftCore (contracts/soroban/sweeft-core/src/lib.rs):

  lst_new   topics [sym, listing_id]            value [seller, price, qty]
  lst_buy   topics [sym, listing_id, escrow_id] value [buyer, seller]
  esc_new   topics [sym, escrow_id]             value [buyer, seller, amount]
  attested  topics [sym, escrow_id]             value [verifier, evidence_hash]
  carrier   topics [sym, escrow_id]             value [carrier, status]
  released  topics [sym, escrow_id]             value [seller, amount]
  refunded  topics [sym, escrow_id]             value [buyer, amount]

Amounts are token base units (stroops for native XLM).
"""

from __future__ import annotations

from dataclasses import dataclass, field


def _native(xdr_value):
    """Decode one base64 SCVal XDR string to a Python native value."""
    from stellar_sdk.scval import to_native

    return to_native(xdr_value)


def decode_event(event) -> dict:
    """EventInfo (stellar_sdk.soroban_rpc) → plain dict with decoded topics/value."""
    return {
        "ledger": event.ledger,
        "tx_hash": event.transaction_hash,
        "contract_id": event.contract_id,
        "topics": [_native(t) for t in (event.topic or [])],
        "value": _native(event.value),
        "id": event.id,
    }


def _int(value) -> int:
    return int(str(value))


def _addr(value) -> str:
    """Normalise stellar_sdk Address objects (and plain strings) to G.../C..."""
    return str(getattr(value, "address", value))


@dataclass
class Projection:
    listings: dict = field(default_factory=dict)
    escrows: dict = field(default_factory=dict)

    def apply(self, decoded: dict) -> None:
        topics = decoded.get("topics") or []
        if not topics:
            return
        kind = topics[0]
        value = decoded.get("value") or []
        if kind == "lst_new" and len(topics) >= 2:
            seller, price, quantity = value[0], _int(value[1]), _int(value[2])
            self.listings[_int(topics[1])] = {
                "id": _int(topics[1]),
                "seller": _addr(seller),
                "price": price,
                "quantity": quantity,
                "quantity_remaining": quantity,
                "status": "Active",
            }
        elif kind == "lst_buy" and len(topics) >= 3:
            listing = self.listings.get(_int(topics[1]))
            if listing is not None:
                listing["quantity_remaining"] = max(
                    0, listing.get("quantity_remaining", 0) - 1
                )
                if listing["quantity_remaining"] == 0:
                    listing["status"] = "Sold"
                listing.setdefault("escrow_ids", []).append(_int(topics[2]))
        elif kind == "esc_new" and len(topics) >= 2:
            buyer, seller, amount = value[0], value[1], _int(value[2])
            self.escrows[_int(topics[1])] = {
                "id": _int(topics[1]),
                "buyer": _addr(buyer),
                "seller": _addr(seller),
                "amount": amount,
                "status": "Funded",
                "carrier_delivered": False,
                "carrier_status": None,
                "evidence_attested": False,
                "verifiers": [],
            }
        elif kind == "attested" and len(topics) >= 2:
            escrow = self.escrows.get(_int(topics[1]))
            if escrow is not None and value and _addr(value[0]) not in escrow["verifiers"]:
                escrow["verifiers"].append(_addr(value[0]))
        elif kind == "carrier" and len(topics) >= 2:
            escrow = self.escrows.get(_int(topics[1]))
            if escrow is not None and len(value) >= 2:
                escrow["carrier_status"] = value[1]
                escrow["carrier_delivered"] = str(value[1]) == "DELIVERED"
        elif kind == "released" and len(topics) >= 2:
            escrow = self.escrows.get(_int(topics[1]))
            if escrow is not None:
                escrow["status"] = "Completed"
        elif kind == "refunded" and len(topics) >= 2:
            escrow = self.escrows.get(_int(topics[1]))
            if escrow is not None:
                escrow["status"] = "Refunded"

    def apply_all(self, decoded_events) -> "Projection":
        for decoded in decoded_events:
            self.apply(decoded)
        return self


def project_events(events) -> Projection:
    """Fold raw RPC EventInfo objects (any order-safe sequence) into state."""
    decoded = [decode_event(e) for e in events]
    decoded.sort(key=lambda d: (d["ledger"], str(d.get("id") or "")))
    return Projection().apply_all(decoded)
