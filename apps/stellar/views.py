"""Stellar HTTP endpoints (stateless; backed by Soroban RPC reads).

- GET /stellar/health/            config + RPC liveness
- GET /stellar/projection/       ?start_ledger=N  event-sourced listings/escrows
- GET /stellar/escrow/<id>/       live simulated get_escrow read
                                  (needs STELLAR_READ_SOURCE_ADDRESS env:
                                  any funded testnet account used only as
                                  the simulation source, never signing)

Persistence into Django models is the next step; these views prove the
Django -> integrations.stellar path end-to-end (see
docs/STELLAR_CONVERSION.md).
"""

import os

from django.http import JsonResponse

from integrations.stellar.client import get_config, rpc_contract_events, rpc_health
from integrations.stellar.indexer import project_events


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

    source = os.environ.get("STELLAR_READ_SOURCE_ADDRESS", "")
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
