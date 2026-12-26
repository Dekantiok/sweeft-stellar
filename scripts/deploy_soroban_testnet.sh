#!/usr/bin/env bash
# Deploy Sweeft Core to Stellar testnet and initialise it.
#
# Prerequisites:
#   - stellar CLI:  cargo install --locked stellar-cli   (or the release binary)
#   - a funded testnet deployer identity (this script creates/funds one via
#     friendbot, storing the secret in the stellar CLI keystore, never in repo)
#
# Env you must provide:
#   SWEEFT_STELLAR_TOKEN_CONTRACT_ID   SAC token contract used for escrow
#                                      settlement (e.g. testnet USDC SAC, or a
#                                      SAC you deployed/minted for the demo)
# Optional:
#   DEPLOYER_NAME=SweeftDeployer  STELLAR_NETWORK=testnet
#   FEE_BPS=200  THRESHOLD=1
#
# Output: prints SWEEFT_STELLAR_CORE_CONTRACT_ID=... to paste into .env.
set -euo pipefail

DEPLOYER_NAME="${DEPLOYER_NAME:-sweeft-deployer}"
NETWORK="${STELLAR_NETWORK:-testnet}"
FEE_BPS="${FEE_BPS:-200}"
THRESHOLD="${THRESHOLD:-1}"
TOKEN_ID="${SWEEFT_STELLAR_TOKEN_CONTRACT_ID:-}"

if ! command -v stellar >/dev/null 2>&1; then
  echo "stellar CLI not found. Install: cargo install --locked stellar-cli" >&2
  exit 1
fi
if [ -z "$TOKEN_ID" ]; then
  echo "Set SWEEFT_STELLAR_TOKEN_CONTRACT_ID to the SAC token contract id to settle escrows in." >&2
  exit 1
fi

# Deployer identity + friendbot funding (testnet only).
stellar keys generate --network "$NETWORK" "$DEPLOYER_NAME" 2>/dev/null || true
DEPLOYER_ADDRESS="$(stellar keys address "$DEPLOYER_NAME")"
TREASURY_ADDRESS="$DEPLOYER_ADDRESS"
echo "Deployer/treasury: $DEPLOYER_ADDRESS"
stellar keys fund --network "$NETWORK" "$DEPLOYER_NAME" || true

WASM="contracts/soroban/target/wasm32-unknown-unknown/release/sweeft_core.wasm"
[ -f "$WASM" ] || {
  echo "Wasm not built. Run: cargo build --manifest-path contracts/soroban/Cargo.toml --target wasm32-unknown-unknown --release" >&2
  exit 1
}

CONTRACT_ID="$(stellar contract deploy \
  --wasm "$WASM" \
  --source-account "$DEPLOYER_NAME" \
  --network "$NETWORK")"
echo "Deployed: $CONTRACT_ID"

# init(owner, token, treasury, dispute_board, fee_bps, threshold)
# Dispute board left unset here; call set_dispute_board later once the
# board contract exists (see docs/STELLAR_CONVERSION.md, Phase 2).
stellar contract invoke --id "$CONTRACT_ID" \
  --source-account "$DEPLOYER_NAME" \
  --network "$NETWORK" \
  --send yes \
  -- init \
  --owner "$DEPLOYER_ADDRESS" \
  --token "$TOKEN_ID" \
  --treasury "$TREASURY_ADDRESS" \
  --dispute-board "" \
  --fee-bps "$FEE_BPS" \
  --threshold "$THRESHOLD" || \
stellar contract invoke --id "$CONTRACT_ID" \
  --source-account "$DEPLOYER_NAME" \
  --network "$NETWORK" \
  --send yes \
  -- init \
  --owner "$DEPLOYER_ADDRESS" \
  --token "$TOKEN_ID" \
  --treasury "$TREASURY_ADDRESS" \
  --fee-bps "$FEE_BPS" \
  --threshold "$THRESHOLD"

echo
echo "SWEEFT_STELLAR_CORE_CONTRACT_ID=$CONTRACT_ID"
echo "SWEEFT_STELLAR_TOKEN_CONTRACT_ID=$TOKEN_ID"
