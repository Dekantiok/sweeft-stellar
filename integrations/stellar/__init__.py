"""Stellar / Soroban integration (replaces integrations/qorechain).

Read-only Soroban RPC access + config (`client`), the event-sourced
indexer projection (`indexer`), and unsigned-XDR building for Freighter
signing (`transactions`). See docs/STELLAR_CONVERSION.md.
"""

from .client import StellarConfig, get_config, is_valid_stellar_address
from .indexer import Projection, decode_event, project_events
from .transactions import prepare_invoke, simulate_read, submit_signed

__all__ = [
    "StellarConfig",
    "get_config",
    "is_valid_stellar_address",
    "Projection",
    "decode_event",
    "project_events",
    "prepare_invoke",
    "simulate_read",
    "submit_signed",
]
