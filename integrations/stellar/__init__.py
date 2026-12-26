"""Stellar / Soroban integration (replaces integrations/qorechain).

Phase 1 of the Stellar conversion (see docs/STELLAR_CONVERSION.md):
read-only Soroban RPC access + config. Transaction building/signing is
done client-side via Freighter (static/js/stellar-wallet.js); the
backend XDR-building step lands with the indexer port.
"""

from .client import StellarConfig, get_config, is_valid_stellar_address
from .indexer import Projection, decode_event, project_events

__all__ = [
    "StellarConfig",
    "get_config",
    "is_valid_stellar_address",
    "Projection",
    "decode_event",
    "project_events",
]
