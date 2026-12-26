"""Build (unsigned) Soroban invoke transactions for Freighter signing.

Flow: Django builds + simulates/prepares the envelope server-side
(`prepare_invoke`), the browser wallet signs it with Freighter
(static/js/stellar-wallet.js), and the signed XDR comes back to
`submit_signed`. The server never holds user keys.

Verified against live testnet: preparing `create_listing` and simulating
`get_escrow` against the deployed SweeftCore (see docs/STELLAR_CONVERSION.md).
"""

from __future__ import annotations

from .client import StellarConfig, get_config


def _server(config: StellarConfig | None = None):
    from stellar_sdk import SorobanServer

    cfg = config or get_config()
    return SorobanServer(cfg.rpc_url)


# ---------------------------------------------------------------------------
# SCVal argument helpers (contract argument order lives in lib.rs)
# ---------------------------------------------------------------------------

def arg_address(address: str):
    from stellar_sdk.scval import to_address

    return to_address(address)


def arg_option_address(address: str | None):
    """Soroban Option<Address> on protocol/SDK 30: Some = the inner value
    itself, None = SCV_VOID. (The old vec-of-0/1 encoding traps the host
    with InvalidAction — verified live against testnet simulation.)
    """
    from stellar_sdk.scval import to_address, to_void

    if address is None:
        return to_void()
    return to_address(address)


def arg_i128(value) -> object:
    from stellar_sdk.scval import to_int128

    return to_int128(int(value))


def arg_u32(value) -> object:
    from stellar_sdk.scval import to_uint32

    return to_uint32(int(value))


def arg_u64(value) -> object:
    from stellar_sdk.scval import to_uint64

    return to_uint64(int(value))


def arg_string(value: str):
    from stellar_sdk.scval import to_string

    return to_string(value)


def arg_bytes32_hex(hex_value: str):
    from stellar_sdk.scval import to_bytes

    raw = bytes.fromhex(hex_value.removeprefix("0x"))
    if len(raw) != 32:
        raise ValueError("bytes32 argument must be exactly 32 bytes (64 hex chars)")
    return to_bytes(raw)


def arg_bool(value: bool):
    from stellar_sdk.scval import to_bool

    return to_bool(bool(value))


# ---------------------------------------------------------------------------
# Transaction building / submission
# ---------------------------------------------------------------------------

def _contract_id(config: StellarConfig) -> str:
    contract_id = config.sweeft_core_contract_id
    if not contract_id:
        raise ValueError("SWEEFT_STELLAR_CORE_CONTRACT_ID is not set (deploy first)")
    return contract_id


def prepare_invoke(
    source_address: str,
    function_name: str,
    args: list,
    contract_id: str | None = None,
    config: StellarConfig | None = None,
) -> str:
    """Simulate + assemble an unsigned invoke envelope; return its XDR.

    The returned XDR contains the Soroban auth entries produced by
    simulation; Freighter signs it as-is and `submit_signed` sends it.
    """
    from stellar_sdk import TransactionBuilder

    cfg = config or get_config()
    contract_id = contract_id or _contract_id(cfg)
    server = _server(cfg)
    source_account = server.load_account(source_address)
    tx = (
        TransactionBuilder(
            source_account=source_account,
            network_passphrase=cfg.network_passphrase,
            base_fee=100,
        )
        .append_invoke_contract_function_op(
            contract_id=contract_id,
            function_name=function_name,
            parameters=list(args),
        )
        .set_timeout(300)
        .build()
    )
    prepared = server.prepare_transaction(tx)
    return prepared.to_xdr()


def simulate_read(
    source_address: str,
    function_name: str,
    args: list,
    contract_id: str | None = None,
    config: StellarConfig | None = None,
):
    """Simulate a read-only call and return the decoded native result."""
    from stellar_sdk import TransactionBuilder
    from stellar_sdk.scval import to_native

    cfg = config or get_config()
    contract_id = contract_id or _contract_id(cfg)
    server = _server(cfg)
    source_account = server.load_account(source_address)
    tx = (
        TransactionBuilder(
            source_account=source_account,
            network_passphrase=cfg.network_passphrase,
            base_fee=100,
        )
        .append_invoke_contract_function_op(
            contract_id=contract_id,
            function_name=function_name,
            parameters=list(args),
        )
        .set_timeout(300)
        .build()
    )
    response = server.simulate_transaction(tx)
    results = getattr(response, "results", None) or []
    if not results:
        raise RuntimeError(f"simulation returned no results: {response}")
    return to_native(results[0].xdr)


def submit_signed(signed_xdr: str, config: StellarConfig | None = None) -> dict:
    """Submit a Freighter-signed envelope; return {hash, status}."""
    cfg = config or get_config()
    response = _server(cfg).send_transaction(signed_xdr)
    return {
        "hash": getattr(response, "hash", None),
        "status": getattr(response, "status", None),
        "error_result_xdr": getattr(response, "error_result_xdr", None),
    }
