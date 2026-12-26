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

## Status: deployed on Stellar testnet (2026-12-26)

- **Contract (v2, live):** `CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW`
  — https://lab.stellar.org/r/testnet/contract/CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW
- **Settlement token:** native XLM SAC
  `CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC`
  (`stellar contract id asset --asset native --network testnet`)
- **Init:** owner = deployer `GAPD4BQCZW4X6W4CT2A25BNNEVT7BWCWFRB7GRJBDGV3P7QOCY2CVLBE`
  (also treasury), fee 200 bps, verifier threshold 1, no dispute board wired.
- **Live end-to-end (v1 run, tx hashes):** deploy
  `85dc1278…785231`, init `65eac105…7348a`, register_carrier `b6ddf882…9ae`,
  create_listing `1978bd57…be67b` (listing 0), purchase `69e01730…e864`
  (escrow 0, 10,000,000 stroops), attest_carrier DELIVERED `09596a13…a1fd`,
  confirm_receipt `332c6679…4342`, release `df281136…4de9` (seller credit
  8,820,000 = 9,000,000 goods − 2% fee; carrier credit 1,000,000),
  withdraw_credits `f6593d10…2b7c`. The same flow was re-run on v2
  (which adds the `esc_new` event on purchases); `credits_of(seller)` read
  back `"8820000"` after release there too.
- **Indexer verified live:** `integrations/stellar/indexer.py` projected the
  v2 events into listing 0 (Active, 4 remaining) and escrow 0 (Completed,
  correct buyer/seller/amount).
- v1 (`CBF4YAYDFJN4BXD7FTLZ7GZY4IVKDWLDCE47DOC6P3UGXUJKB7IA5G3S`) is
  superseded by v2 and must not be used.

## Phase 1 — done and verified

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
stellar contract build --manifest-path contracts/soroban/Cargo.toml
# target/wasm32v1-none/release/sweeft_core.wasm (~23 KB optimised)
```

> **Toolchain note (learned the hard way):** the first build used
> soroban-sdk 22 + `wasm32-unknown-unknown`. Rust ≥1.82 emits
> reference-types by default for that target, which the protocol-30 host
> rejects at deploy (`reference-types not enabled`), and `-C
> target-feature=-reference-types` did not fully suppress it. The fix was
> soroban-sdk **30** + `wasm32v1-none` built via `stellar contract build`
> (sdk 30's build script requires it). Tests pass unchanged on sdk 30.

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
5. **Django pages** still read QoreChain (`integrations/qorechain/`,
   `SweeftWallet` in templates). The indexer *core* is ported
   (`integrations/stellar/indexer.py`, verified live) but is not yet wired
   into Django views/models, and there are no simulated `get_escrow` reads
   or Freighter template flows yet.
6. **Persistent-storage TTLs** are bumped on write (10k ledgers ≈ 1.4 days
   at 5s/ledger — enough for the demo; production needs renewal policy).

## Deploy to testnet

Done — see "Status" above. Reproduce with `scripts/deploy_soroban_testnet.sh`
(stellar-cli v30, `stellar contract build`, native-XLM SAC default).

## Phase 2/3 — done since Phase 1

- **Backend XDR building** (`integrations/stellar/transactions.py`):
  `prepare_invoke` (simulate+assemble unsigned envelope for Freighter),
  `simulate_read`, `submit_signed`, typed SCVal arg helpers. Verified live:
  `get_escrow(0)` decodes to the Completed escrow; `create_listing`
  prepares cleanly with and without a logistics partner. Gotcha found and
  fixed: on protocol/SDK 30, `Option<T>` encodes as the inner value /
  `SCV_VOID`, **not** a 0/1-element vec (vec encoding traps the host).
  Multi-authoriser calls (e.g. `purchase_with_quote`: buyer + seller)
  produce one auth entry per authoriser in the prepared envelope;
  Freighter signs for the connected account.
- **Django wiring** (`apps/stellar`, stateless RPC-backed):
  `GET /stellar/health/`, `GET /stellar/projection/?start_ledger=N`,
  `GET /stellar/escrow/<id>/` (simulation read), and the
  `manage.py sync_stellar --start-ledger N` command. All verified live
  through Django's test client. Projections are **not yet persisted** to
  models — that, plus scheduling `sync_stellar`, is the next step.
- **Regression:** existing Django suite still passes (218 tests, run on a
  sqlite settings shim since dev settings require PostgreSQL);
  `manage.py check` clean.

## Decision: DAO + DisputeBoard panels descoped for the Stellar demo

`SweeftDAO2` (stake-weighted governance) and the staked/resolver
`SweeftDisputeBoard` are **not ported** for the hackathon build. Rationale:
the escrow/marketplace core is the judging surface; governance stays
single-owner (`owner` in SweeftCore, board-address interface preserved so
a board contract can be wired later via one-shot `set_dispute_board`).
The legacy Django DAO/dispute apps and Solidity contracts remain in the
repo as reference/history and are **not** part of the Stellar demo path.
Revisit after the demo: port the board first (it guards real funds),
DAO second.

## Remaining

1. Persist projections to Django models + schedule `sync_stellar`;
   Freighter template flow (connect → prepare → sign → submit → poll).
2. Delete/isolate the QoreChain stack once Django views no longer import
   it (`integrations/qorechain`, Solidity `contracts/src`, QoreX
   templates); full README rewrite around Stellar.
3. Publish the orphan history to `main` (baseline preserved via the
   `baseline-qorechain-v11` tag) — done in this phase; see git history.
