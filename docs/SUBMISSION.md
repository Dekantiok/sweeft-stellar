# DoraHacks submission — paste-ready text (Stellar Hacks: Full Orbit)

Repo (public): https://github.com/Dekantiok/sweeft-stellar

## Title

Sweeft — secured commerce escrow on Stellar (Soroban)

## Tagline

On-chain listings, wallet-authorised escrow, and carrier/verifier proof of
delivery — the whole deal secured, settled in XLM or any SAC token.

## Description

Sweeft is a marketplace escrow dApp on Stellar Soroban. Sellers create
on-chain listings with pinned price and metadata hash; buyers fund escrow
atomically at purchase (settlement in a Soroban token — native XLM SAC in
the testnet demo, any SAC/stablecoin works). Funds release only with the
buyer's wallet authorisation, or on proven delivery (registered carrier
`DELIVERED` attestation or M-of-N verifier attestations) plus deadline;
otherwise the buyer can refund after the deadline. Sellers can also issue
discount quotes that settle through escrow only with the seller's own
co-signature (single-use, expirable, nonce-bound).

Stack: Rust Soroban contract (`SweeftCore`, deployed on testnet), Python
`stellar-sdk` backend that prepares/simulates transactions and indexes
contract events into Django models, and a Freighter-powered web UI
(connect → prepare → sign auth entries → tx-sign last → submit → poll).
The server never holds user keys.

Who it's for: online sellers/buyers and their carriers/verifiers who want
payment protection without a platform custoding funds.

## Links

- Contract (testnet): CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW
  https://lab.stellar.org/r/testnet/contract/CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW
- Settlement token (native XLM SAC): CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC
- Verified txs (all SUCCESS, see README table):
  - escrow release df281136f725a30863e83825025acdbb9751607a1146b77d470cccc25a544de9
  - listing creation bc81bcb87dfadfe89d55d74b7db01a6e803419820e845212d2e854a629901638
  - quote purchase d03d418cebf6b32f8b2949d1d1d8094013eb74a20be1fd3bfcb2e85bc6ad10b8

## How to run

One command (no PostgreSQL, no secrets, no .env edits needed):

    ./scripts/demo.sh

Then open http://127.0.0.1:8000 and connect Freighter on Stellar Testnet.
Full instructions, environment variables, and honest limitations are in
the README ("How to run", "Status & limitations").

## Honest limitations

- Testnet demo in native XLM (any SAC can be configured at init).
- Dispute-board/DAO contracts are interface-only for now (single-owner
  admin + one-shot board wiring); escrow core is fully on-chain.
- Browser signing relies on current Freighter Soroban auth-entry signing;
  identical server-side signing paths are covered by tests (23 Django +
  7 Rust) and were exercised live against testnet.
