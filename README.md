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
| `GET /stellar/escrow/0/` | Live simulated `get_escrow(0)` read (needs `STELLAR_READ_SOURCE_ADDRESS`) |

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

## Licence

MIT — see [LICENSE](LICENSE).
