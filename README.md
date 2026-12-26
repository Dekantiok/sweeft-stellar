# Sweeft

**Securing the whole deal on Stellar: where you buy/sell, how you pay/get
paid, and how items are received/sent — with proof at every leg.**

Ordinary marketplaces show you what to buy, then leave payment and shipping
to trust. Sweeft secures all three legs on-chain:

- **Where you buy/sell.** On-chain listings with pinned prices and
  hash-anchored metadata; a purchase reverts if price or metadata changed
  since you reviewed them. Sellers can quote a discount price that buyers
  settle against (seller-authorised, nonce-consumed, expirable).
- **How you pay / get paid.** Escrow holds the buyer's funds in the
  contract. Release requires the buyer's own wallet authorisation — funds
  move only when the buyer (or proven delivery plus deadline) says so.
  Settlement is credits-based with a snapshotted 2% fee.
- **How items are received/sent.** A registered carrier's `DELIVERED`
  attestation and M-of-N verifier attestations count as proof of delivery;
  only proof blocks the buyer's refund path. The seller's mere "shipped"
  claim never does.

**Who it's for:** online sellers and buyers (and the carriers/verifiers who
serve them) who want marketplace payment protection without a platform
custodying funds — e.g. independent sellers, digital-goods and physical-goods
merchants settling in XLM or any SAC token (stablecoins included).

## Status: live on Stellar testnet

- **Contract:** `SweeftCore` —
  [`CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW`](https://lab.stellar.org/r/testnet/contract/CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW)
  (Soroban testnet), settling in native XLM via its SAC
  (`CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC`).
- **Live end-to-end run:** listing created → purchased (escrow funded with
  10,000,000 stroops) → carrier `DELIVERED` attestation → buyer receipt
  confirmed → release. Seller credited and withdrew **8,820,000** stroops
  (9,000,000 goods − 2% fee); carrier credited **1,000,000** for proven
  delivery. Contract tests: `7 passed` (`cargo test`).
- **Django:** a Freighter-powered marketplace UI (home with live
  listings/escrows, sell form, listing purchase, escrow actions:
  confirm/attest/release/refund/withdraw) on top of Stellar health,
  event-projection, and escrow-read endpoints
  (`/stellar/health/`, `/stellar/projection/`, `/stellar/escrow/<id>/`)
  plus `manage.py sync_stellar`, all backed by live Soroban RPC reads.
  The server prepares unsigned XDR; the user's Freighter wallet signs.
  Seller-signed quote purchases are live too (verified on testnet:
  0.5 XLM quote settled into escrow against a 1 XLM ask).
- Testnet only. Testnet XLM has no value.

### Verified transactions (check them on the explorer)

| What | Transaction |
|---|---|
| Full escrow lifecycle → release (seller withdrew 8,820,000 stroops) | [`df281136…`](https://lab.stellar.org/r/testnet/tx/df281136f725a30863e83825025acdbb9751607a1146b77d470cccc25a544de9) (ledger 6452117) |
| Entry-signed listing creation on the live contract | [`bc81bcb8…`](https://lab.stellar.org/r/testnet/tx/bc81bcb87dfadfe89d55d74b7db01a6e803419820e845212d2e854a629901638) (ledger 6454006) |
| Seller-quote purchase settled (0.5 XLM vs 1 XLM ask, escrow funded) | [`d03d418c…`](https://lab.stellar.org/r/testnet/tx/d03d418cebf6b32f8b2949d1d1d8094013eb74a20be1fd3bfcb2e85bc6ad10b8) (ledger 6454031) |

## How to run

One command — no PostgreSQL, no secrets, no `.env` editing (deployed
testnet ids are defaults in code; override via env if you redeploy):

```bash
./scripts/demo.sh
```

This creates `.venv`, installs requirements, migrates a local SQLite DB,
syncs Soroban events, and serves the demo. Then open
**http://127.0.0.1:8000**, install/connect [Freighter](https://freighter.app/)
(set it to **Stellar Testnet**, fund it from the testnet faucet if needed)
and trade: sell an item, buy a listing, then confirm/attest/release from
the escrow page. Judges: the on-chain flows above were verified with
headless wallet keys exercising the identical prepare/sign/submit code
paths the browser uses; the one untested-in-CI step is Freighter's
in-browser signing prompt itself.

Manual / production variant: see Quick start below (PostgreSQL via
`config/settings/development.py`, or `config.settings.production`).

## Quick start

### Contracts (Rust / Soroban)

```bash
# Tests
cargo test --manifest-path contracts/soroban/Cargo.toml

# Build (requires stellar-cli v30; produces wasm32v1-none wasm)
stellar contract build --manifest-path contracts/soroban/Cargo.toml
```

### Deploy to testnet

```bash
scripts/deploy_soroban_testnet.sh   # builds, deploys, initialises, prints contract id
```

### Django app

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # contract ids + STELLAR_* settings pre-filled
python manage.py migrate    # PostgreSQL (see config/settings/development.py)
python manage.py sync_stellar   # fold Soroban events into DB projections (re-run / schedule for freshness)
python manage.py runserver
```

Then try:

| Endpoint | What it shows |
|---|---|
| `/` | Marketplace home: live listings + escrows from contract events |
| `/sell/` | Create a listing (Freighter-signed) |
| `/listings/<id>/` | Listing detail + buy (funds escrow atomically) |
| `/escrows/<id>/` | Escrow detail + actions (confirm, attest, release, refund, withdraw) |
| `GET /stellar/health/` | Network, RPC liveness, deployed contract ids |
| `GET /stellar/projection/?start_ledger=<n>` | Listings/escrows folded from contract events since ledger `<n>` |
| `GET /stellar/escrow/0/` | Live simulated `get_escrow(0)` read (simulation source defaults to the deployer testnet account) |

Users interact with the contract from **Freighter**:
`static/js/stellar-wallet.js` connects and signs prepared envelopes built
server-side by `integrations/stellar/transactions.py`. The server never
holds user keys.

## How it works

```
Browser (Freighter) ──signs XDR──▶ Django ──prepare/simulate──▶ Soroban RPC
                                     │                              │
                                     ├── integrations/stellar/      ▼
                                     │   client · indexer       SweeftCore
                                     └── apps/stellar/ (API)    (listings,
                                                                  escrow,
                                                                  attestations)
```

- **Venue:** `create_listing` pins seller, price, quantity, metadata URI +
  hash, and an optional logistics split. `purchase` checks deadline bounds,
  price cap, and metadata hash, then atomically funds the escrow.
- **Payment:** the contract holds funds; `release` (buyer-authorised)
  settles goods-minus-fee to the seller, the logistics amount to the
  carrier *only on proven delivery* (otherwise back to the buyer), and the
  fee snapshot split 70% treasury / 30% dispute board — all as withdrawable
  credits, never mid-settlement pushes.
- **Delivery:** carrier attestation (`DELIVERED` only) or verifier
  threshold marks `evidence_attested`. `refund_after_deadline` is available
  only after the deadline and only with no proof of delivery.
- **Quotes:** `purchase_with_quote` settles at a seller-authorised price
  (≤ listing price, unexpired, single-use nonce per buyer).
- **Disputes:** only the configured dispute-board address may freeze
  (`raise_dispute`) and settle (`resolve_dispute`) an escrow.

Full details — storage layout, events, trust model, build/deploy
operations, and known limitations — in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Repository map

| Path | What it is |
|---|---|
| `contracts/soroban/sweeft-core/` | SweeftCore Soroban contract (Rust) + tests |
| `contracts/soroban/` | Cargo workspace (`stellar contract build` entry point) |
| `integrations/stellar/` | Soroban RPC client, event indexer, XDR transaction builder |
| `apps/stellar/` | Django pages + endpoints + `sync_stellar` command |
| `templates/stellar/` | Marketplace UI templates (home, sell, listing, escrow) |
| `static/js/sweeft-actions.js` | Connect → prepare → sign → submit → poll flow |
| `static/js/stellar-wallet.js` | Freighter connect/sign helper |
| `scripts/demo.sh` | One-command local demo (SQLite, migrate + sync + serve) |
| `scripts/deploy_soroban_testnet.sh` | Build + deploy + init to testnet |
| `docs/ARCHITECTURE.md` | Architecture, deployment, operations |

## Configuration

See [`.env.example`](.env.example). The Stellar-relevant variables:

| Variable | Meaning |
|---|---|
| `STELLAR_NETWORK` | `testnet` (default) or `mainnet` |
| `STELLAR_SOROBAN_RPC_URL` | Soroban RPC endpoint |
| `STELLAR_HORIZON_URL` | Horizon endpoint |
| `SWEEFT_STELLAR_CORE_CONTRACT_ID` | Deployed SweeftCore contract id |
| `SWEEFT_STELLAR_TOKEN_CONTRACT_ID` | SAC token used for settlement |
| `STELLAR_READ_SOURCE_ADDRESS` | Funded account used only as simulation source for read endpoints |

## Status & limitations (honest list)

- **Testnet demo.** Settlement token is the native-XLM SAC on testnet;
  point `init` at any SAC (e.g. a stablecoin) for other setups.
- **Browser signing** depends on Freighter signing Soroban auth entries +
  the transaction (current Freighter does this); server-side prepare/
  submit/poll and the identical headless signing path are test-covered.
- **Governance/disputes:** single-owner admin plus a dispute-board
  *address* interface (one-shot wiring). Full DAO/board contracts are
  future work — see `docs/ARCHITECTURE.md`.
- **Freshness:** DB projections update when `sync_stellar` runs
  (the demo script runs it at startup; schedule it for a long-lived
  instance). Until the first sync, pages fall back to live RPC reads.
- **TTL:** persistent contract entries are bumped on write (10k ledgers
  ≈ 1.4 days) — fine for the demo, needs a renewal policy in production.

## Licence

MIT — see [LICENSE](LICENSE).
