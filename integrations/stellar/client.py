"""Read-only Stellar Soroban RPC client (stellar-sdk).

Only APIs verified against the live testnet RPC are wrapped here:
health, network info, latest ledger, contract events, account load.
Contract *writes* are authorised by users in Freighter and submitted
as signed XDR; building those envelopes is the next conversion phase.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

TESTNET_RPC_URL = "https://soroban-testnet.stellar.org"
TESTNET_NETWORK_PASSPHRASE = "Test SDF Network ; September 2015"
MAINNET_RPC_URL = "https://soroban.stellar.org"
MAINNET_NETWORK_PASSPHRASE = "Public Global Stellar Network ; September 2015"


@dataclass(frozen=True)
class StellarConfig:
    network: str  # "testnet" | "mainnet"
    rpc_url: str
    network_passphrase: str
    horizon_url: str
    sweeft_core_contract_id: str  # Soroban contract id (C...), empty until deployed
    token_contract_id: str  # SAC token used for escrow settlement (C...)

    @property
    def is_testnet(self) -> bool:
        return self.network == "testnet"


def get_config() -> StellarConfig:
    network = os.environ.get("STELLAR_NETWORK", "testnet").lower()
    if network not in ("testnet", "mainnet"):
        raise ValueError(f"STELLAR_NETWORK must be testnet|mainnet, got {network!r}")
    is_testnet = network == "testnet"
    return StellarConfig(
        network=network,
        rpc_url=os.environ.get(
            "STELLAR_SOROBAN_RPC_URL", TESTNET_RPC_URL if is_testnet else MAINNET_RPC_URL
        ),
        network_passphrase=(
            TESTNET_NETWORK_PASSPHRASE if is_testnet else MAINNET_NETWORK_PASSPHRASE
        ),
        horizon_url=os.environ.get(
            "STELLAR_HORIZON_URL",
            "https://horizon-testnet.stellar.org"
            if is_testnet
            else "https://horizon.stellar.org",
        ),
        sweeft_core_contract_id=os.environ.get("SWEEFT_STELLAR_CORE_CONTRACT_ID", ""),
        token_contract_id=os.environ.get("SWEEFT_STELLAR_TOKEN_CONTRACT_ID", ""),
    )


def is_valid_stellar_address(address: str) -> bool:
    """True if `address` is a well-formed Stellar account address (G...)."""
    if not address or not isinstance(address, str):
        return False
    try:
        from stellar_sdk import Keypair

        Keypair.from_public_key(address)
        return True
    except Exception:
        return False


def _server(config: StellarConfig | None = None):
    from stellar_sdk import SorobanServer

    cfg = config or get_config()
    return SorobanServer(cfg.rpc_url)


def rpc_health(config: StellarConfig | None = None) -> dict:
    resp = _server(config).get_health()
    return {
        "status": resp.status,
        "latest_ledger": resp.latest_ledger,
        "oldest_ledger": resp.oldest_ledger,
    }


def rpc_network(config: StellarConfig | None = None) -> dict:
    resp = _server(config).get_network()
    return {
        "friendbot_url": resp.friendbot_url,
        "passphrase": resp.passphrase,
        "protocol_version": resp.protocol_version,
    }


def rpc_latest_ledger(config: StellarConfig | None = None) -> int:
    resp = _server(config).get_latest_ledger()
    return int(resp.sequence)


def rpc_account_exists(address: str, config: StellarConfig | None = None) -> bool:
    if not is_valid_stellar_address(address):
        return False
    try:
        _server(config).load_account(address)
        return True
    except Exception:
        return False


def rpc_contract_events(
    start_ledger: int,
    contract_id: str | None = None,
    limit: int = 100,
    config: StellarConfig | None = None,
) -> list:
    """Recent Soroban events for the Sweeft Core contract (indexer feed)."""
    from stellar_sdk.soroban_rpc import EventFilter, EventFilterType

    cfg = config or get_config()
    contract_id = contract_id or cfg.sweeft_core_contract_id
    if not contract_id:
        raise ValueError("SWEEFT_STELLAR_CORE_CONTRACT_ID is not set (deploy first)")
    # NOTE: no topics filter — the RPC wildcard form returned no rows for
    # this contract in live testing; contract-id filtering is sufficient.
    filters = [
        EventFilter(
            type=EventFilterType.CONTRACT,
            contract_ids=[contract_id],
        )
    ]
    resp = _server(cfg).get_events(start_ledger=start_ledger, filters=filters, limit=limit)
    return list(resp.events or [])
