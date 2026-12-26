#!/usr/bin/env bash
# Deploy Sweeft Core to Stellar testnet and initialise it. (SDK / CLI v30)
#
# Prerequisites:
#   - stellar CLI v30+:  cargo install --locked stellar-cli
#     (or the release binary for your arch from stellar/stellar-cli releases)
#   - Rust >= 1.84 with the wasm32v1-none target
#     (soroban-sdk 30 refuses wasm32-unknown-unknown on Rust >= 1.82 and
#      refuses plain `cargo build` — always build via `stellar contract build`)
#
# Deployed (2026-12-26, see docs/STELLAR_CONVERSION.md):
#   contract  CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW  (v2)
#   token     CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC  (native XLM SAC)
#   deployer  GAPD4BQCZW4X6W4CT2A25BNNEVT7BWCWFRB7GRJBDGV3P7QOCY2CVLBE
#   (v1 CBF4YAYDFJN4BXD7FTLZ7GZY4IVKDWLDCE47DOC6P3UGXUJKB7IA5G3S lacked the
#    esc_new event on purchases and is superseded by v2.)
#
# Env overrides: DEPLOYER_NAME, STELLAR_NETWORK, FEE_BPS, THRESHOLD,
#                SWEEFT_STELLAR_TOKEN_CONTRACT_ID
set -euo pipefail

DEPLOYER_NAME="${DEPLOYER_NAME:-sweeft-deployer}"
NETWORK="${STELLAR_NETWORK:-testnet}"
FEE_BPS="${FEE_BPS:-200}"
THRESHOLD="${THRESHOLD:-1}"
# Default settlement token: native XLM SAC on testnet
# (`stellar contract id asset --asset native --network testnet`).
TOKEN_ID="${SWEEFT_STELLAR_TOKEN_CONTRACT_ID:-CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC}"

command -v stellar >/dev/null 2>&1 || { echo "stellar CLI not found: cargo install --locked stellar-cli" >&2; exit 1; }

cd "$(dirname "$0")/../contracts/soroban"
stellar contract build --manifest-path Cargo.toml
WASM="target/wasm32v1-none/release/sweeft_core.wasm"
[ -f "$WASM" ] || { echo "wasm missing after build: $WASM" >&2; exit 1; }

stellar keys generate --network "$NETWORK" "$DEPLOYER_NAME" 2>/dev/null || true
DEPLOYER_ADDRESS="$(stellar keys address "$DEPLOYER_NAME")"
stellar keys fund --network "$NETWORK" "$DEPLOYER_NAME" || true

CONTRACT_ID="$(stellar contract deploy \
  --wasm "$WASM" \
  --source-account "$DEPLOYER_NAME" \
  --network "$NETWORK")"
echo "Deployed: $CONTRACT_ID"

# init(owner, token, treasury, dispute_board?, fee_bps, threshold)
# dispute_board is optional; omit it until the board contract exists.
stellar contract invoke --id "$CONTRACT_ID" \
  --source-account "$DEPLOYER_NAME" \
  --network "$NETWORK" \
  --send yes \
  -- init \
  --owner "$DEPLOYER_ADDRESS" \
  --token "$TOKEN_ID" \
  --treasury "$DEPLOYER_ADDRESS" \
  --fee-bps "$FEE_BPS" \
  --threshold "$THRESHOLD"

echo
echo "SWEEFT_STELLAR_CORE_CONTRACT_ID=$CONTRACT_ID"
echo "SWEEFT_STELLAR_TOKEN_CONTRACT_ID=$TOKEN_ID"
