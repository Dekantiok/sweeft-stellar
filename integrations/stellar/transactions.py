"""Build (unsigned) Soroban invoke transactions for Freighter signing.

Flow: Django builds + simulates/prepares the envelope server-side
(`prepare_invoke`), the browser wallet signs it with Freighter
(static/js/stellar-wallet.js), and the signed XDR comes back to
`submit_signed`. The server never holds user keys.

Verified against live testnet: preparing `create_listing` and simulating
`get_escrow` against the deployed SweeftCore (see docs/ARCHITECTURE.md).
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


def merge_signatures(xdr_a: str, xdr_b: str, config: StellarConfig | None = None) -> str:
    """Merge two independently-signed copies of the *same* transaction.

    Used for multi-authoriser calls (e.g. quote purchases need the seller's
    and the buyer's signatures): signer 1 signs the prepared envelope,
    signer 2 signs the returned envelope, and the signature sets are
    unioned onto one envelope. Raises ValueError if the envelopes are not
    the same transaction.
    """
    from stellar_sdk import TransactionEnvelope

    cfg = config or get_config()
    env_a = TransactionEnvelope.from_xdr(xdr_a, cfg.network_passphrase)
    env_b = TransactionEnvelope.from_xdr(xdr_b, cfg.network_passphrase)
    if env_a.hash_hex() != env_b.hash_hex() and _tx_fingerprint(env_a) != _tx_fingerprint(env_b):
        raise ValueError("envelopes are different transactions; cannot merge signatures")
    seen = {}
    for sig in list(env_a.signatures or []) + list(env_b.signatures or []):
        seen[bytes(sig.signature)] = sig
    # Keep env_b's body (it may carry the second signer's auth-entry
    # signatures, which do not affect the tx hash) with unioned envelope sigs.
    env_b.signatures = list(seen.values())
    return env_b.to_xdr()


def _tx_fingerprint(env) -> tuple:
    """Identity of the intended transaction ignoring signatures/auth-entry sigs."""
    tx = env.transaction
    source_obj = getattr(tx, "source", None) or getattr(tx, "source_account", None)
    parts = [str(source_obj or ""), str(getattr(tx, "sequence", "")), str(getattr(tx, "fee", ""))]
    for op in tx.operations:
        host_fn = getattr(op, "host_function", None)
        if host_fn is not None:
            parts.append(host_fn.to_xdr())
        elif hasattr(op, "to_xdr_object"):
            parts.append(op.to_xdr_object().to_xdr())
        else:
            parts.append(repr(op))
    return tuple(parts)


def authorize_envelope_entries(
    xdr: str,
    keypair,
    valid_until_ledger: int | None = None,
    config: StellarConfig | None = None,
    sign_tx: bool = True,
) -> str:
    """Sign Soroban auth entries for `keypair`'s address (+ tx sig if source).

    Protocol 27+ hosts require entry-level signatures for non-source
    authorisers; envelope-only signing fails with txBAD_AUTH_EXTRA.
    Entry signing does not change the tx hash, so parties can sign the
    same envelope sequentially. Source-account entries are left unchanged
    by the SDK helper (the tx signature covers the source account).
    """
    from stellar_sdk import TransactionEnvelope
    from stellar_sdk.auth import authorize_entry

    cfg = config or get_config()
    env = TransactionEnvelope.from_xdr(xdr, cfg.network_passphrase)
    if valid_until_ledger is None:
        from .client import rpc_latest_ledger

        valid_until_ledger = rpc_latest_ledger(cfg) + 1000
    tx = env.transaction
    for op in tx.operations:
        if not hasattr(op, "auth"):
            continue
        signed_entries = []
        for entry in op.auth or []:
            cred = entry.credentials
            keep = entry
            try:
                addr_type = cred.type
                # SOROBAN_CREDENTIALS_ADDRESS* carry .address; source-account
                # entries (type 2 in older encoding) are handled by SDK as-is.
                entry_address = None
                addr_obj = getattr(cred, "address", None)
                if addr_obj is not None:
                    from stellar_sdk import Address as SdkAddress

                    entry_address = SdkAddress.from_xdr_sc_address(addr_obj).public_key
                if entry_address is None or entry_address == keypair.public_key:
                    keep = authorize_entry(entry, keypair, valid_until_ledger, cfg.network_passphrase)
            except Exception:
                keep = entry
            signed_entries.append(keep)
        try:
            op.auth = signed_entries
        except Exception:
            pass
    source_obj = getattr(tx, "source", None) or getattr(tx, "source_account", None)
    source_candidates = {
        str(source_obj or ""),
        str(getattr(source_obj, "account_id", "") or ""),
    }
    if sign_tx and keypair.public_key in source_candidates:
        env.sign(keypair)
    return env.to_xdr()


def submit_signed(signed_xdr: str, config: StellarConfig | None = None) -> dict:
    """Submit a Freighter-signed envelope; return {hash, status} (JSON-safe strings)."""
    cfg = config or get_config()
    response = _server(cfg).send_transaction(signed_xdr)
    status = getattr(response, "status", None)
    status = getattr(status, "value", status)
    return {
        "hash": getattr(response, "hash", None),
        "status": str(status).upper() if status is not None else None,
        "error_result_xdr": getattr(response, "error_result_xdr", None),
    }
