# Sweeft on Stellar — conversion from sweeft-qorechain

Sweeft was originally built for **Build Before Q-Day** (QoreChain): Solidity
contracts on QoreChain Diana, ML-DSA-87 post-quantum signatures verified by
the `pqcVerify` precompile, QoreX native wallet, Django marketplace UI.

This repository is being converted to a **Stellar Soroban hackathon** build:

- on-chain layer rewritten in **Soroban (Rust)** under `contracts/soroban/`
- Django application kept; chain access moves to `integrations/stellar/`
  (Python `stellar-sdk`, Soroban RPC)
- wallet moves from QoreX to **Freighter** (`static/js/stellar-wallet.js`)
- settlement asset is a **Stellar Asset Contract (SAC)** token instead of
  native QOR over the Cosmos bank lane

The pre-conversion code is preserved in the `baseline-qorechain-v11` tag
(commit `f3cda0a`) on the remote. The Stellar work happens on the
`stellar-conversion` branch; it has clean (orphan) history by design, so
the QoreChain commit history does not pollute the submission repo. Remote
`main` is only replaced (force-push of the orphan history) once the
conversion branch is reviewed.

## Phase 1 (this commit) — done and verified

### Soroban contract: `contracts/soroban/sweeft-core`

Ports `SweeftVault.sol` + `SweeftMarketplace.sol` into one Soroban contract
(`SweeftCore`) for the hackathon MVP. Merging the two contracts avoids
cross-contract auth plumbing while keeping every user-visible flow:

| QoreChain (Solidity) | Stellar (Soroban) | Notes |
|---|---|---|
| `createListing` / `updatePrice` / `cancelListing` | `create_listing` / `update_price` / `cancel_listing` | seller `require_auth` |
| `purchase` (payable, pins price + metadata hash) | `purchase` | buyer authorises; price pulled in the same tx via SAC `transfer` |
| `purchaseWithQuote` (seller ML-DSA-87 quote sig + nonce) | `purchase_with_quote` | seller authorises the exact call; per-(listing,buyer) nonce consumed |
| `createEscrow` + `fundEscrow` (two-step) | `create_escrow` | **Deviation:** funded atomically in one tx; no unfunded state |
| `markDelivered` (seller claim) | `mark_delivered` | claim only, not proof (parity) |
| `confirmReceipt` | `confirm_receipt` | buyer auth |
| `attestEvidence` (verifier ML-DSA sig, M-of-N registry threshold) | `attest_evidence` | verifier must be registered by owner; verifier authorises tx; once per verifier |
| `attestCarrierEvidence` (`sweeft-carrier-v2` payload, DELIVERED = proof) | `attest_carrier` | carrier must be the escrow's logistics partner **and** registered; carrier authorises tx |
| `release` (buyer ML-DSA-87 `pqcVerify`) | `release` | buyer `require_auth` replaces the PQ signature check |
| `refundAfterDeadline` (buyer ML-DSA-87) | `refund_after_deadline` | proof (carrier/verifier) blocks refund, parity |
| `raiseDispute` / `resolveDispute` (board-only) | same names | only the stored dispute-board address may call |
| credits-only settlement, `withdrawCredits` | same (`credits_of`, `withdraw_credits`) | no token pushes during settlement |
| fee snapshot (2% = 200 bps, 70/30 treasury/board) | `fee_bps_snapshot` per escrow | parity, incl. bounds `[1 day, 90 days]` deadlines |

Verified:

```bash
cargo test --manifest-path contracts/soroban/Cargo.toml
# 7 passed; 0 failed
cargo build --manifest-path contracts/soroban/Cargo.toml \
  --target wasm32-unknown-unknown --release
# sweeft_core.wasm (~81 KB)
```

`snapshots/` output from `cargo test` is committed under
`contracts/soroban/sweeft-core/test_snapshots/` (Soroban test snapshots).

### Django / wallet

- `integrations/stellar/client.py` — read-only Soroban RPC (health,
  network, latest ledger, account load, contract events) + validated
  config from `STELLAR_*` / `SWEEFT_STELLAR_*` env vars. Verified against
  live testnet RPC (`soroban-testnet.stellar.org`, healthy).
- `static/js/stellar-wallet.js` — Freighter helper (`connect`,
  `signTransaction`). The legacy QoreX helper remains for reference.
- `requirements.txt` — adds `stellar-sdk==17.1.0`. The QoreChain packages
  are kept during conversion because the existing Django apps still import
  them; they are removed in Phase 2.

## Not ported yet / known gaps (honest list)

1. **DAO (`SweeftDAO2.sol`) and DisputeBoard panels** — not ported. The
   vault keeps the board-*address* interface (only it can freeze/resolve);
   governance is single-owner (`owner`) until the DAO port. Fee/treasury
   snapshot semantics are preserved so this stays compatible.
2. **Post-quantum signatures** — dropped, by necessity: Stellar has no
   ML-DSA precompile. Authorisation is Soroban Ed25519 auth. The
   product claim changes from "PQ-gated" to "wallet-authorised escrow";
   the README must not claim PQ on Stellar.
3. **Deposit vaults / native Cosmos lane** — dropped. SAC transfers are
   atomic; there is no per-user deposit-ledger split-fund on Soroban.
4. **Seller-quote domain-separated payloads** (`sweeft-quote-v1` strings,
   `buildQuoteMessage`, …) — replaced by seller tx auth + nonce. Django's
   `/api/ai/seller-mandate/*` ML-DSA endpoints are legacy.
5. **Django indexer/wallet pages** still read QoreChain (`integrations/
   qorechain/`, `SweeftWallet` in templates). Phase 2: port the indexer to
   Soroban `get_events` + `simulate` reads, swap templates to Freighter.
6. **Persistent-storage TTLs** are bumped on write (10k ledgers ≈ 1.4 days
   at 5s/ledger — enough for the demo; production needs renewal policy).
7. **Testnet deployment not done in Phase 1** — run the script below.
   The contract is wasm-built and unit-tested, but no contract id exists
   yet; `SWEEFT_STELLAR_CORE_CONTRACT_ID` stays empty until then.

## Deploy to testnet (Phase 1 exit criterion)

```bash
# 1. Toolchain
cargo install --locked stellar-cli        # or release binary from stellar-cli releases
rustup target add wasm32-unknown-unknown

# 2. Build
cargo build --manifest-path contracts/soroban/Cargo.toml \
  --target wasm32-unknown-unknown --release

# 3. Pick the settlement SAC (testnet USDC SAC or your own minted SAC),
#    export it, deploy + init:
export SWEEFT_STELLAR_TOKEN_CONTRACT_ID=C...   # your SAC contract id
scripts/deploy_soroban_testnet.sh

# 4. Put the printed SWEEFT_STELLAR_CORE_CONTRACT_ID into .env and verify:
.venv/bin/python -c "from integrations.stellar.client import rpc_health, get_config; print(get_config()); print(rpc_health())"
```

## Phase 2 plan

1. Deploy to testnet, record contract id + init/check txs here.
2. Port Django indexer: Soroban events (`lst_new`, `lst_buy`, `attest`,
   `carrier`, `esc_new`, `released`, `refunded`) → projections; reads via
   simulated `get_escrow`/`get_listing`.
3. Backend XDR building (`stellar-sdk` TransactionBuilder + Soroban
   `prepare_transaction`) so templates can: connect Freighter → sign →
   submit → poll.
4. Port DisputeBoard (staked panels) and DAO2, or explicitly descope them
   from the hackathon demo and remove their UI.
5. Delete/isolate the QoreChain stack (`integrations/qorechain`,
   Solidity `contracts/src`, QoreX templates) once nothing imports it;
   rewrite README around Stellar; run the full Django test suite.
6. Publish: force-push the orphan `stellar-conversion` history to `main`
   (baseline remains reachable via the `baseline-qorechain-v11` tag).
