# Sweeft on Stellar — architecture & operations

Sweeft secures all three legs of a marketplace deal — **venue** (listings),
**payment** (escrow), and **delivery** (carrier/verifier proof) — on Stellar
Soroban, with a Django application for discovery, indexing, and UX.

## Live deployment (testnet)

| Item | Value |
|---|---|
| SweeftCore contract | `CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW` |
| Settlement token | Native XLM SAC `CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC` |
| Deployer / owner / treasury | `GAPD4BQCZW4X6W4CT2A25BNNEVT7BWCWFRB7GRJBDGV3P7QOCY2CVLBE` |
| Fee | 200 bps (2%), snapshot per escrow; 70% treasury / 30% dispute board |
| Verifier threshold | 1 (M-of-N configurable by owner) |
| Network | Stellar testnet (`soroban-testnet.stellar.org`) |

Explorer: <https://lab.stellar.org/r/testnet/contract/CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW>

Superseded v1: `CBF4YAYDFJN4BXD7FTLZ7GZY4IVKDWLDCE47DOC6P3UGXUJKB7IA5G3S`
(missing purchase `esc_new` events; do not use).

## Contract: SweeftCore (`contracts/soroban/sweeft-core`)

One Soroban contract covering marketplace + vault, settled in a Soroban
token (SAC). Amounts are token base units (stroops for native XLM).

**Listings** — `create_listing(seller, price, quantity, metadata_uri,
metadata_hash, logistics_partner?, logistics_fee)`, `update_price`,
`cancel_listing`, `get_listing`. Metadata stays off-chain; its hash is
pinned on-chain and checked at purchase (`MetadataMismatch`).

**Purchases** — `purchase(buyer, listing_id, delivery_deadline, max_price,
expected_metadata_hash)` and `purchase_with_quote(buyer, listing_id,
delivery_deadline, quote_price, expires_at)`. The full price is pulled
from the buyer into the contract in the same transaction (atomic funding;
no unfunded escrow state). Quote purchases require the seller's Soroban
authorisation of the exact call, and consume a per-(listing, buyer) nonce.

**Escrow lifecycle** —
`create_escrow` (direct, atomic funding) → `mark_delivered` (seller *claim*,
not proof) / `confirm_receipt` (buyer) / `attest_carrier` (registered
carrier who is the escrow's logistics partner; `DELIVERED` = proof) /
`attest_evidence` (registered verifiers, M-of-N threshold, once each) →
`release` (buyer auth; eligible on buyer confirm, or on proof after the
delivery deadline) → settlement. `refund_after_deadline` (buyer auth;
blocked by carrier/verifier proof). `raise_dispute` / `resolve_dispute`
(only the configured dispute-board address).

**Settlement** is credits-only: release/refund/dispute never push tokens
mid-settlement. Recipients call `withdraw_credits`. Fees are snapshotted
into each escrow at creation, so later fee changes cannot alter in-flight
deals. Delivery deadlines are bounded to `[1 day, 90 days]`.

**Events** (consumed by the indexer): `lst_new`, `lst_buy`, `esc_new`,
`attested`, `carrier`, `released`, `refunded`.

**Storage:** config in instance storage; listings/escrows/credits in
persistent storage with TTL bumps on write.

## Django integration (`integrations/stellar/`, `apps/stellar/`)

- `client.py` — Soroban RPC reads (health, network, latest ledger, account
  load, contract events) + validated config from `STELLAR_*` env vars.
- `indexer.py` — decodes contract events and folds them into
  listing/escrow projections.
- `transactions.py` — builds unsigned invoke envelopes server-side
  (`prepare_invoke`), simulates reads (`simulate_read`), submits signed
  envelopes (`submit_signed`). Typed SCVal arg helpers included. Note:
  on protocol/SDK 30, `Option<T>` encodes as the inner value / `SCV_VOID`,
  not a 0/1-element vec.
- `apps/stellar` — `GET /stellar/health/`, `GET /stellar/projection/`,
  `GET /stellar/escrow/<id>/`, and `manage.py sync_stellar`.
  Projections persist to `StellarListing`/`StellarEscrow` models with a
  `SyncState` ledger cursor: each sync folds new events in one DB
  transaction (seed from DB → apply → upsert → advance cursor), so
  re-runs are idempotent. The home page reads the DB first and falls
  back to a live paginated fetch when nothing is synced yet. Schedule
  `python manage.py sync_stellar` with your cron/timer of choice.
  Event fetching paginates RPC cursors
  (`rpc_contract_events_paginated`): a single `get_events` call only
  scans a bounded window and returns empty pages for sparse contracts
  while the cursor advances, so the loop walks until the cursor reaches
  the latest ledger.
- **UI** (`templates/stellar/`, `static/js/sweeft-actions.js`) —
  `/` (live listings/escrows), `/sell/`, `/listings/<id>/` (buy),
  `/escrows/<id>/` (confirm/attest/release/refund/withdraw). Flow:
  connect Freighter → `POST /api/stellar/prepare/` (whitelisted
  functions, server-built SCVal args, authoriser must equal source) →
  Freighter signs → `POST /api/stellar/submit/` →
  `GET /api/stellar/tx/<hash>/` polling. Live detail reads use
  `STELLAR_READ_SOURCE_ADDRESS` purely as a simulation source.
- `static/js/stellar-wallet.js` — Freighter helper (`connect`,
  `signTransaction`). Users sign in their wallet; the server never holds
  user keys. Multi-authoriser calls (e.g. quote purchase) carry one auth
  entry per authoriser in the prepared envelope (not yet wired in the UI).

## Build & test

```bash
# Contracts (Rust >= 1.84 recommended; stellar-cli v30)
cargo test --manifest-path contracts/soroban/Cargo.toml          # 7 tests
stellar contract build --manifest-path contracts/soroban/Cargo.toml
# -> contracts/soroban/target/wasm32v1-none/release/sweeft_core.wasm

# Django (PostgreSQL per config/settings/development.py)
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # STELLAR_* + SWEEFT_STELLAR_* contract ids included
.venv/bin/python manage.py check
.venv/bin/python manage.py test tests
```

> Build note: always build with `stellar contract build` (sdk 30 requires
> it and targets `wasm32v1-none`). Plain `cargo build` for
> `wasm32-unknown-unknown` produces reference-types Wasm that the host
> rejects on Rust ≥ 1.82.

## Deploy (testnet)

```bash
export SWEEFT_STELLAR_TOKEN_CONTRACT_ID=CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC
scripts/deploy_soroban_testnet.sh
```

The script builds, deploys, initialises (owner/treasury = deployer,
200 bps fee, threshold 1), and prints the contract id for `.env`.

## Known limitations

- Governance and dispute panels: single `owner` plus a dispute-board
  *address* interface (one-shot `set_dispute_board`). Full DAO/board
  contracts are future work; fund-moving dispute resolution must only be
  wired to a contract that itself enforces panel rules.
- Projections persist via `sync_stellar`; keeping them fresh depends on
  whatever schedules the command (cron / Render Cron / systemd timer).
- Persistent-storage TTLs are bumped on write (10k ledgers ≈ 1.4 days at
  ~5s/ledger) — sufficient for the demo; production needs a renewal policy.
- Before the first sync, the home page falls back to walking every RPC
  event page per request (~seconds when cold).
- Quote purchases are wired end-to-end (listing page: buyer prepares →
  entry-signs → stash → seller entry-signs → merge → buyer tx-signs last
  → submit; verified live at 0.5 XLM vs 1 XLM ask). Signing order matters
  on protocol 27+: auth entries first (both parties), transaction
  signature last or the host rejects with `txBAD_AUTH`. The browser flow
  relies on Freighter signing Soroban auth entries + the transaction;
  the headless equivalent (`authorize_envelope_entries` in
  `integrations/stellar/transactions.py`) is proven live.
