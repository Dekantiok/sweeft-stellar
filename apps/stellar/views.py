"""Stellar HTTP endpoints (stateless; backed by Soroban RPC reads).

- GET /stellar/health/            config + RPC liveness
- GET /stellar/projection/       ?start_ledger=N  event-sourced listings/escrows
- GET /stellar/escrow/<id>/       live simulated get_escrow read
                                  (needs STELLAR_READ_SOURCE_ADDRESS env:
                                  any funded testnet account used only as
                                  the simulation source, never signing)

Persistence into Django models is the next step; these views prove the
Django -> integrations.stellar path end-to-end (see
docs/ARCHITECTURE.md).
"""

import json
import os
import time
from decimal import Decimal, InvalidOperation

from django.http import JsonResponse
from django.shortcuts import render

from integrations.stellar.client import (
    get_config,
    is_valid_stellar_address,
    rpc_contract_events,
    rpc_contract_events_paginated,
    rpc_health,
    rpc_transaction_status,
)
from integrations.stellar.indexer import project_events
from integrations.stellar.transactions import (
    arg_address,
    arg_bool,
    arg_bytes32_hex,
    arg_i128,
    arg_option_address,
    arg_string,
    arg_u32,
    arg_u64,
    merge_signatures,
    prepare_invoke,
    submit_signed,
)


def health(request):
    cfg = get_config()
    payload = {
        "network": cfg.network,
        "rpc_url": cfg.rpc_url,
        "contract_id": cfg.sweeft_core_contract_id or None,
        "token_contract_id": cfg.token_contract_id or None,
    }
    try:
        payload["rpc"] = rpc_health(cfg)
        payload["ok"] = payload["rpc"].get("status") == "healthy"
    except Exception as exc:  # RPC unreachable etc.
        payload["ok"] = False
        payload["rpc_error"] = f"{type(exc).__name__}: {exc}"
    return JsonResponse(payload, status=200 if payload["ok"] else 502)


def projection(request):
    raw_start = request.GET.get("start_ledger")
    if raw_start is None:
        return JsonResponse(
            {"error": "start_ledger query param is required (see /stellar/health/ for oldest_ledger)"},
            status=400,
        )
    try:
        start_ledger = int(raw_start)
        limit = min(int(request.GET.get("limit", "200")), 1000)
    except ValueError:
        return JsonResponse({"error": "start_ledger/limit must be integers"}, status=400)
    cfg = get_config()
    try:
        events = rpc_contract_events(start_ledger=start_ledger, limit=limit, config=cfg)
        projected = project_events(events)
    except Exception as exc:
        return JsonResponse(
            {"error": f"{type(exc).__name__}: {exc}"}, status=502
        )
    return JsonResponse(
        {
            "start_ledger": start_ledger,
            "events": len(events),
            "listings": projected.listings,
            "escrows": projected.escrows,
        }
    )


def escrow_detail(request, escrow_id):
    from integrations.stellar.transactions import arg_u32, simulate_read

    source = _read_source()
    if not source:
        return JsonResponse(
            {
                "error": (
                    "STELLAR_READ_SOURCE_ADDRESS is not set; simulation reads "
                    "need a source account (any funded testnet account)"
                )
            },
            status=400,
        )
    cfg = get_config()
    try:
        result = simulate_read(
            source, "get_escrow", [arg_u32(escrow_id)], config=cfg
        )
    except Exception as exc:
        return JsonResponse(
            {"error": f"{type(exc).__name__}: {exc}"}, status=502
        )
    return JsonResponse({"escrow_id": escrow_id, "escrow": _normalize(result)})


def _normalize(value):
    """Make simulate_read output JSON-safe (Address objects, enum lists...)."""
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        items = [_normalize(v) for v in value]
        # Soroban unit enums decode as 1-element lists, e.g. ["Completed"].
        if len(items) == 1 and isinstance(items[0], str):
            return items[0]
        return items
    if hasattr(value, "address"):  # stellar_sdk Address
        return value.address
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return value


# ---------------------------------------------------------------------------
# HTML pages (RPC-backed, stateless)
# ---------------------------------------------------------------------------

def _short(address) -> str:
    a = str(address or "")
    return f"{a[:6]}…{a[-4:]}" if len(a) > 12 else a


def _fmt_xlm(stroops) -> str:
    try:
        value = Decimal(int(str(stroops))) / Decimal(10_000_000)
    except Exception:
        return str(stroops)
    return format(value.normalize(), "f")


def _read_source() -> str:
    return get_config().read_source_address or os.environ.get("STELLAR_READ_SOURCE_ADDRESS", "")


def _default_start_ledger(cfg) -> int:
    # Oldest retained ledger: the paginated fetch walks forward from here,
    # so the UI sees every event since deployment (within RPC retention).
    health_data = rpc_health(cfg)
    return int(health_data.get("oldest_ledger") or 0)


def _simulate(source, function_name, args, cfg):
    from integrations.stellar.transactions import simulate_read

    return _normalize(simulate_read(source, function_name, args, config=cfg))


def _db_projection():
    """DB-backed projection rows, or None when nothing is synced yet."""
    from django.db import OperationalError

    from .models import StellarEscrow, StellarListing, SyncState

    try:
        listing_rows = list(StellarListing.objects.all())
        escrow_rows = list(StellarEscrow.objects.all())
        synced_ledger = SyncState.get_solo().last_ledger or None
    except OperationalError:
        return None
    if not listing_rows and not escrow_rows:
        return None
    listings = [
        {
            "id": row.external_id,
            "seller": row.seller,
            "seller_short": _short(row.seller),
            "price": row.price,
            "price_xlm": _fmt_xlm(row.price),
            "quantity": row.quantity,
            "quantity_remaining": row.quantity_remaining,
            "status": row.status,
        }
        for row in sorted(listing_rows, key=lambda r: r.external_id, reverse=True)
    ]
    escrows = [
        {
            "id": row.external_id,
            "buyer": row.buyer,
            "buyer_short": _short(row.buyer),
            "seller": row.seller,
            "seller_short": _short(row.seller),
            "amount": row.amount,
            "amount_xlm": _fmt_xlm(row.amount),
            "status": row.status,
        }
        for row in sorted(escrow_rows, key=lambda r: r.external_id, reverse=True)
    ]
    return listings, escrows, synced_ledger


def home_page(request):
    cfg = get_config()
    listings, escrows, error = [], [], None
    synced_ledger = None
    db_projection = _db_projection()
    if db_projection is not None:
        listings, escrows, synced_ledger = db_projection
        return render(
            request,
            "stellar/home.html",
            {
                "listings": listings,
                "escrows": escrows,
                "error": None,
                "synced_ledger": synced_ledger,
                "network": cfg.network,
                "contract_id": cfg.sweeft_core_contract_id,
            },
        )
    try:
        start = int(request.GET.get("start_ledger") or _default_start_ledger(cfg))
        events = rpc_contract_events_paginated(start_ledger=start, config=cfg)
        projected = project_events(events)
        listings = [
            {
                **item,
                "seller_short": _short(item.get("seller")),
                "price_xlm": _fmt_xlm(item.get("price", 0)),
            }
            for item in sorted(projected.listings.values(), key=lambda x: x["id"], reverse=True)
        ]
        escrows = [
            {
                **item,
                "buyer_short": _short(item.get("buyer")),
                "seller_short": _short(item.get("seller")),
                "amount_xlm": _fmt_xlm(item.get("amount", 0)),
            }
            for item in sorted(projected.escrows.values(), key=lambda x: x["id"], reverse=True)
        ]
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    return render(
        request,
        "stellar/home.html",
        {
            "listings": listings,
            "escrows": escrows,
            "error": error,
            "synced_ledger": synced_ledger,
            "network": cfg.network,
            "contract_id": cfg.sweeft_core_contract_id,
        },
    )


def sell_page(request):
    cfg = get_config()
    return render(request, "stellar/sell.html", {"network": cfg.network})


def listing_page(request, listing_id):
    cfg = get_config()
    listing, error = None, None
    source = _read_source()
    if not source:
        error = (
            "STELLAR_READ_SOURCE_ADDRESS is not set on the server, so live "
            "listing reads are unavailable. (Set it to any funded testnet "
            "account; it is used only as a simulation source.)"
        )
    else:
        try:
            listing = _simulate(source, "get_listing", [arg_u32(listing_id)], cfg)
            if isinstance(listing, dict):
                listing["price_xlm"] = _fmt_xlm(listing.get("price", 0))
                listing["logistics_fee_xlm"] = _fmt_xlm(listing.get("logistics_fee", 0))
                listing["seller_short"] = _short(listing.get("seller"))
                listing["logistics_partner_short"] = _short(listing.get("logistics_partner"))
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
    return render(
        request,
        "stellar/listing.html",
        {"listing": listing, "listing_id": listing_id, "error": error, "network": cfg.network},
    )


def escrow_page(request, escrow_id):
    cfg = get_config()
    escrow, error = None, None
    release_eligible = refundable = False
    credits = {}
    source = _read_source()
    if not source:
        error = (
            "STELLAR_READ_SOURCE_ADDRESS is not set on the server, so live "
            "escrow reads are unavailable. (Set it to any funded testnet "
            "account; it is used only as a simulation source.)"
        )
    else:
        try:
            escrow = _simulate(source, "get_escrow", [arg_u32(escrow_id)], cfg)
            if isinstance(escrow, dict):
                escrow["amount_xlm"] = _fmt_xlm(escrow.get("amount", 0))
                escrow["logistics_amount_xlm"] = _fmt_xlm(escrow.get("logistics_amount", 0))
                escrow["buyer_short"] = _short(escrow.get("buyer"))
                escrow["seller_short"] = _short(escrow.get("seller"))
                escrow["logistics_partner_short"] = _short(escrow.get("logistics_partner"))
                release_eligible = bool(
                    _simulate(source, "is_release_eligible", [arg_u32(escrow_id)], cfg)
                )
                refundable = bool(
                    _simulate(source, "is_refundable", [arg_u32(escrow_id)], cfg)
                )
                for label, addr in (
                    ("buyer", escrow.get("buyer")),
                    ("seller", escrow.get("seller")),
                    ("carrier", escrow.get("logistics_partner")),
                    ("treasury", escrow.get("treasury_snapshot")),
                ):
                    if addr:
                        balance = _simulate(source, "credits_of", [arg_address(addr)], cfg)
                        if balance:
                            credits[label] = {"address": addr, "amount_xlm": _fmt_xlm(balance)}
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
    return render(
        request,
        "stellar/escrow.html",
        {
            "escrow": escrow,
            "escrow_id": escrow_id,
            "release_eligible": release_eligible,
            "refundable": refundable,
            "credits": credits,
            "error": error,
            "network": cfg.network,
        },
    )


# ---------------------------------------------------------------------------
# Prepare / submit API (Freighter signs in the browser)
# ---------------------------------------------------------------------------

def _stroops(value, *, allow_zero=False) -> int:
    try:
        amount = Decimal(str(value)) * Decimal(10_000_000)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"invalid amount: {value!r}")
    if amount != amount.to_integral_value():
        raise ValueError("amount has more than 7 decimal places")
    stroops = int(amount)
    if stroops < 0 or (stroops == 0 and not allow_zero):
        raise ValueError("amount must be positive")
    return stroops


def _require_address(value, field) -> str:
    if not is_valid_stellar_address(str(value or "")):
        raise ValueError(f"{field} must be a valid Stellar address")
    return str(value)


def _require_hex64(value, field) -> str:
    text = str(value or "").removeprefix("0x")
    if len(text) != 64:
        raise ValueError(f"{field} must be 64 hex characters (32 bytes)")
    try:
        bytes.fromhex(text)
    except ValueError:
        raise ValueError(f"{field} must be hex")
    return text


def _build_args(function_name, source, args):
    """Map JSON args -> (SCVal list, authoriser). Authoriser must be `source`."""
    a = args or {}
    if function_name == "create_listing":
        return [
            arg_address(source),
            arg_i128(_stroops(a.get("price_xlm"))),
            arg_u32(int(a["quantity"])),
            arg_string(str(a["metadata_uri"])[:256]),
            arg_bytes32_hex(_require_hex64(a.get("metadata_hash"), "metadata_hash")),
            arg_option_address(
                _require_address(a["logistics_partner"], "logistics_partner")
                if a.get("logistics_partner")
                else None
            ),
            arg_i128(_stroops(a.get("logistics_fee_xlm", "0") or "0", allow_zero=True)),
        ], source
    if function_name == "purchase":
        days = int(a.get("deadline_days", 7))
        if not 1 <= days <= 90:
            raise ValueError("deadline_days must be between 1 and 90")
        return [
            arg_address(source),
            arg_u32(int(a["listing_id"])),
            arg_u64(int(time.time()) + days * 86_400),
            arg_i128(_stroops(a.get("max_price_xlm"))),
            arg_bytes32_hex(
                _require_hex64(a.get("expected_metadata_hash"), "expected_metadata_hash")
            ),
        ], source
    if function_name == "purchase_with_quote":
        days = int(a.get("deadline_days", 7))
        if not 1 <= days <= 90:
            raise ValueError("deadline_days must be between 1 and 90")
        expires_at = int(a["expires_at"])
        now = int(time.time())
        if not now < expires_at <= now + 7 * 86_400:
            raise ValueError("expires_at must be within the next 7 days")
        return [
            arg_address(source),
            arg_u32(int(a["listing_id"])),
            arg_u64(now + days * 86_400),
            arg_i128(_stroops(a.get("quote_price_xlm"))),
            arg_u64(expires_at),
        ], source
    if function_name in ("confirm_receipt", "mark_delivered", "release", "refund_after_deadline"):
        return [arg_address(source), arg_u32(int(a["escrow_id"]))], source
    if function_name == "attest_carrier":
        status = str(a.get("status", "DELIVERED"))
        if status not in ("DELIVERED", "IN_TRANSIT", "LOST", "RETURNED"):
            raise ValueError("invalid carrier status")
        return [
            arg_address(source),
            arg_u32(int(a["escrow_id"])),
            arg_string(str(a["tracking_number"])[:128]),
            arg_string(status),
        ], source
    if function_name == "attest_evidence":
        return [
            arg_address(source),
            arg_u32(int(a["escrow_id"])),
            arg_bytes32_hex(_require_hex64(a.get("evidence_hash"), "evidence_hash")),
        ], source
    if function_name == "withdraw_credits":
        return [arg_address(source)], source
    raise ValueError(f"function not allowed from the web UI: {function_name}")


def prepare_api(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    try:
        body = json.loads(request.body or b"{}")
    except (ValueError, TypeError):
        return JsonResponse({"error": "invalid JSON body"}, status=400)
    source = str(body.get("source") or "")
    function_name = str(body.get("function") or "")
    if not is_valid_stellar_address(source):
        return JsonResponse({"error": "source must be a valid Stellar address"}, status=400)
    try:
        sc_args, authoriser = _build_args(function_name, source, body.get("args") or {})
        if authoriser != source:
            return JsonResponse(
                {"error": "authoriser must equal the transaction source"}, status=400
            )
        xdr = prepare_invoke(source, function_name, sc_args, config=get_config())
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse({"error": f"{type(exc).__name__}: {exc}"}, status=502)
    return JsonResponse({"xdr": xdr, "function": function_name})


def submit_api(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    try:
        body = json.loads(request.body or b"{}")
    except (ValueError, TypeError):
        return JsonResponse({"error": "invalid JSON body"}, status=400)
    signed_xdr = str(body.get("signed_xdr") or "")
    if not signed_xdr:
        return JsonResponse({"error": "signed_xdr is required"}, status=400)
    try:
        result = submit_signed(signed_xdr, config=get_config())
    except Exception as exc:
        return JsonResponse({"error": f"{type(exc).__name__}: {exc}"}, status=502)
    return JsonResponse(result)


def tx_status_api(request, tx_hash):
    try:
        return JsonResponse(rpc_transaction_status(tx_hash, config=get_config()))
    except Exception as exc:
        return JsonResponse(
            {"error": f"{type(exc).__name__}: {exc}", "status": "NOT_FOUND"}, status=502
        )


# ---------------------------------------------------------------------------
# Seller-quote co-signing flow
#   buyer prepares + signs -> stash -> seller co-signs (signatures merged)
#   -> buyer or seller submits. The contract enforces seller auth + nonce.
# ---------------------------------------------------------------------------

def _quote_body(request):
    try:
        return json.loads(request.body or b"{}")
    except (ValueError, TypeError):
        return None


def quote_partial_api(request):
    """Buyer has signed the prepared quote envelope; stash it for the seller."""
    from .models import QuoteStash

    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    body = _quote_body(request)
    if body is None:
        return JsonResponse({"error": "invalid JSON body"}, status=400)
    try:
        buyer = _require_address(body.get("buyer"), "buyer")
        seller = _require_address(body.get("seller"), "seller")
        listing_id = int(body["listing_id"])
        quote_price = _stroops(body.get("quote_price_xlm"))
        expires_at = int(body["expires_at"])
        signed_xdr = str(body.get("signed_xdr") or "")
        if not signed_xdr:
            raise ValueError("signed_xdr is required")
    except (ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    stash = QuoteStash.objects.create(
        buyer=buyer,
        seller=seller,
        listing_id=listing_id,
        quote_price=quote_price,
        expires_at=expires_at,
        xdr=signed_xdr,
        state=QuoteStash.AWAITING_SELLER,
    )
    return JsonResponse({"id": stash.pk, "state": stash.state})


def quote_pending_api(request):
    """List quote stashes awaiting / ready for the given seller and/or buyer."""
    from .models import QuoteStash

    seller = request.GET.get("seller", "")
    buyer = request.GET.get("buyer", "")
    listing_id = request.GET.get("listing_id", "")
    qs = QuoteStash.objects.exclude(state=QuoteStash.SUBMITTED).order_by("-created_at")
    if seller:
        qs = qs.filter(seller=seller)
    if buyer:
        qs = qs.filter(buyer=buyer)
    if listing_id:
        qs = qs.filter(listing_id=int(listing_id))
    qs = qs[:20]
    return JsonResponse(
        {
            "quotes": [
                {
                    "id": q.pk,
                    "buyer": q.buyer,
                    "seller": q.seller,
                    "listing_id": q.listing_id,
                    "quote_price_xlm": _fmt_xlm(q.quote_price),
                    "expires_at": q.expires_at,
                    "state": q.state,
                    "xdr": q.xdr,
                }
                for q in qs
            ]
        }
    )


def quote_cosign_api(request):
    """Seller signed the stashed envelope; merge signatures -> ready."""
    from .models import QuoteStash

    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    body = _quote_body(request)
    if body is None:
        return JsonResponse({"error": "invalid JSON body"}, status=400)
    try:
        stash = QuoteStash.objects.get(pk=int(body["id"]))
        merged = merge_signatures(
            stash.xdr, str(body["signed_xdr"]), config=get_config()
        )
    except (ValueError, TypeError, KeyError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except QuoteStash.DoesNotExist:
        return JsonResponse({"error": "quote not found"}, status=404)
    except Exception as exc:
        return JsonResponse({"error": f"{type(exc).__name__}: {exc}"}, status=502)
    stash.xdr = merged
    stash.state = QuoteStash.READY
    stash.save(update_fields=["xdr", "state", "updated_at"])
    return JsonResponse({"id": stash.pk, "state": stash.state})


def quote_submit_api(request):
    """Submit a fully-signed quote envelope to the network."""
    from .models import QuoteStash

    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    body = _quote_body(request)
    if body is None:
        return JsonResponse({"error": "invalid JSON body"}, status=400)
    try:
        stash = QuoteStash.objects.get(pk=int(body["id"]))
    except (ValueError, TypeError, KeyError):
        return JsonResponse({"error": "quote id required"}, status=400)
    except QuoteStash.DoesNotExist:
        return JsonResponse({"error": "quote not found"}, status=404)
    if stash.state != QuoteStash.READY:
        return JsonResponse(
            {"error": f"quote is not ready to submit (state={stash.state})"}, status=400
        )
    # The buyer tx-signs LAST (after both parties' entry signatures are in):
    # the submit call carries the buyer's final signed envelope, which the
    # server validates against the stash and submits.
    signed_xdr = str(body.get("signed_xdr") or "")
    if not signed_xdr:
        return JsonResponse(
            {"error": "signed_xdr required: the buyer must sign the ready envelope last"},
            status=400,
        )
    try:
        final_xdr = merge_signatures(stash.xdr, signed_xdr, config=get_config())
        result = submit_signed(final_xdr, config=get_config())
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse({"error": f"{type(exc).__name__}: {exc}"}, status=502)
    stash.tx_hash = result.get("hash")
    stash.state = QuoteStash.SUBMITTED
    stash.save(update_fields=["tx_hash", "state", "updated_at"])
    return JsonResponse({"id": stash.pk, "tx_hash": stash.tx_hash, "status": result.get("status")})
