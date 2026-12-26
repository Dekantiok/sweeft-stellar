#![no_std]
//! Sweeft Core (Stellar / Soroban port)
//!
//! Port of the QoreChain Solidity `SweeftVault` + `SweeftMarketplace`
//! (sweeft-qorechain v11) to a single Soroban contract for the hackathon MVP.
//!
//! What changed on Stellar, and why:
//! - ML-DSA-87 `pqcVerify` signature checks -> Soroban transaction auth
//!   (`require_auth` over Ed25519 / contract auth). The buyer still must
//!   personally authorise `release` / `refund_after_deadline`; a leaked
//!   session key that is not the buyer's Stellar key cannot move funds.
//! - Native QOR / Cosmos bank lane + per-user deposit vaults -> a Soroban
//!   token (Stellar Asset Contract, e.g. testnet USDC or a custom SAC):
//!   `purchase` / `create_escrow` transfer the full price into this
//!   contract atomically in the same transaction. There is no unfunded
//!   escrow state on Soroban (documented deviation from the Solidity
//!   `createEscrow` + `fundEscrow` two-step).
//! - Carrier/verifier ML-DSA payload signatures -> the carrier/verifier
//!   must authorise the attestation transaction itself. Domain separation
//!   is provided by the contract address + escrow id in the call.
//! - Credits-only settlement is preserved: release/refund/dispute never
//!   push tokens mid-settlement; recipients `withdraw_credits` later.
//!
//! Not yet ported (see docs/STELLAR_CONVERSION.md): SweeftDAO2 governance,
//! the staked/resolver DisputeBoard panel (the board *address* interface is
//! preserved: only it may raise/resolve disputes), seller-quote ML-DSA
//! signatures (replaced by seller tx auth + a consumed nonce).

use soroban_sdk::{
    contract, contracterror, contractimpl, contracttype, token, Address, BytesN, Env, String,
};

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

#[contracttype]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum EscrowStatus {
    Funded,
    Completed,
    Cancelled,
    Refunded,
    Disputed,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Escrow {
    pub buyer: Address,
    pub seller: Address,
    /// Total escrowed amount (goods + logistics), in token base units.
    pub amount: i128,
    pub delivery_deadline: u64,
    pub created_at: u64,
    pub status: EscrowStatus,
    /// Seller *claim* of delivery (starts inspection; not proof).
    pub delivered: bool,
    /// Buyer confirmed receipt (full release path).
    pub fulfilled_confirmed: bool,
    /// Verifier threshold met (proof).
    pub evidence_attested: bool,
    pub logistics_partner: Option<Address>,
    pub logistics_amount: i128,
    pub carrier_delivered: bool,
    pub fee_bps_snapshot: u32,
    pub treasury_snapshot: Address,
    pub verifier_attest_count: u32,
}

#[contracttype]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ListingStatus {
    Active,
    Sold,
    Cancelled,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Listing {
    pub seller: Address,
    pub price: i128,
    pub quantity: u32,
    pub status: ListingStatus,
    pub metadata_uri: String,
    pub metadata_hash: BytesN<32>,
    pub logistics_partner: Option<Address>,
    pub logistics_fee: i128,
    pub created_at: u64,
    pub updated_at: u64,
}

#[contracttype]
#[derive(Clone)]
pub enum DataKey {
    Owner,
    Token,
    Treasury,
    DisputeBoard,
    FeeBps,
    Threshold,
    EscrowCount,
    ListingCount,
    Escrow(u32),
    Listing(u32),
    IsVerifier(Address),
    IsCarrier(Address),
    VerifierAttested(u32, Address),
    Credits(Address),
    QuoteNonce(u32, Address),
}

#[contracterror]
#[derive(Copy, Clone, Debug, Eq, PartialEq)]
#[repr(u32)]
pub enum Error {
    AlreadyInitialized = 1,
    NotInitialized = 2,
    InvalidParties = 3,
    InvalidAmount = 4,
    InvalidDeadline = 5,
    InvalidEscrow = 6,
    InvalidStatus = 7,
    NotBuyer = 8,
    NotSeller = 9,
    NotVerifier = 10,
    NotOwner = 11,
    NotDisputeBoard = 12,
    FeeTooHigh = 13,
    NotReleaseEligible = 14,
    NotRefundable = 15,
    NotDisputable = 16,
    NotCarrier = 17,
    ListingNotActive = 18,
    OutOfStock = 19,
    WrongPayment = 20,
    PriceAboveMax = 21,
    MetadataMismatch = 22,
    QuoteExpired = 23,
    AlreadyAttested = 24,
    InvalidMetadata = 25,
    AlreadyWired = 26,
    BadStatus = 27,
}


// ---------------------------------------------------------------------------
// Constants (parity with SweeftVault.sol)
// ---------------------------------------------------------------------------
const MIN_WINDOW: u64 = 86_400; // 1 day
const MAX_WINDOW: u64 = 7_776_000; // 90 days
const MAX_FEE_BPS: u32 = 1_000;
const TREASURY_SHARE_BPS: i128 = 7_000;
const MAX_URI_LEN: u32 = 256;
const MAX_TRACKING_LEN: u32 = 128;
const MAX_STATUS_LEN: u32 = 32;

#[contract]
pub struct SweeftCore;

#[contractimpl]
impl SweeftCore {
    pub fn init(
        env: Env,
        owner: Address,
        token: Address,
        treasury: Address,
        dispute_board: Option<Address>,
        fee_bps: u32,
        threshold: u32,
    ) -> Result<(), Error> {
        if env.storage().instance().has(&DataKey::Owner) {
            return Err(Error::AlreadyInitialized);
        }
        if fee_bps > MAX_FEE_BPS {
            return Err(Error::FeeTooHigh);
        }
        owner.require_auth();
        let s = env.storage().instance();
        s.set(&DataKey::Owner, &owner);
        s.set(&DataKey::Token, &token);
        s.set(&DataKey::Treasury, &treasury);
        s.set(&DataKey::DisputeBoard, &dispute_board);
        s.set(&DataKey::FeeBps, &fee_bps);
        s.set(&DataKey::Threshold, &if threshold == 0 { 1 } else { threshold });
        env.storage().persistent().set(&DataKey::EscrowCount, &0u32);
        env.storage().persistent().set(&DataKey::ListingCount, &0u32);
        Ok(())
    }

    // -- admin --------------------------------------------------------------
    pub fn set_fee_bps(env: Env, new_fee_bps: u32) -> Result<(), Error> {
        let owner = Self::owner(&env)?;
        owner.require_auth();
        if new_fee_bps > MAX_FEE_BPS {
            return Err(Error::FeeTooHigh);
        }
        env.storage().instance().set(&DataKey::FeeBps, &new_fee_bps);
        Ok(())
    }

    pub fn set_treasury(env: Env, new_treasury: Address) -> Result<(), Error> {
        let owner = Self::owner(&env)?;
        owner.require_auth();
        env.storage().instance().set(&DataKey::Treasury, &new_treasury);
        Ok(())
    }

    pub fn transfer_ownership(env: Env, new_owner: Address) -> Result<(), Error> {
        let owner = Self::owner(&env)?;
        owner.require_auth();
        env.storage().instance().set(&DataKey::Owner, &new_owner);
        Ok(())
    }

    /// One-shot wiring, deployer-side (parity with `setDisputeBoard`).
    pub fn set_dispute_board(env: Env, board: Address) -> Result<(), Error> {
        let owner = Self::owner(&env)?;
        owner.require_auth();
        let existing: Option<Address> =
            env.storage().instance().get(&DataKey::DisputeBoard).unwrap_or(None);
        if existing.is_some() {
            return Err(Error::AlreadyWired);
        }
        env.storage().instance().set(&DataKey::DisputeBoard, &Some(board));
        Ok(())
    }

    pub fn set_threshold(env: Env, threshold: u32) -> Result<(), Error> {
        let owner = Self::owner(&env)?;
        owner.require_auth();
        env.storage()
            .instance()
            .set(&DataKey::Threshold, &if threshold == 0 { 1 } else { threshold });
        Ok(())
    }

    pub fn register_verifier(env: Env, verifier: Address) -> Result<(), Error> {
        let owner = Self::owner(&env)?;
        owner.require_auth();
        env.storage().persistent().set(&DataKey::IsVerifier(verifier), &true);
        Ok(())
    }

    pub fn register_carrier(env: Env, carrier: Address) -> Result<(), Error> {
        let owner = Self::owner(&env)?;
        owner.require_auth();
        env.storage().persistent().set(&DataKey::IsCarrier(carrier), &true);
        Ok(())
    }

    pub fn remove_carrier(env: Env, carrier: Address) -> Result<(), Error> {
        let owner = Self::owner(&env)?;
        owner.require_auth();
        if !Self::carrier_registered(&env, carrier.clone()) {
            return Err(Error::NotCarrier);
        }
        env.storage().persistent().remove(&DataKey::IsCarrier(carrier));
        Ok(())
    }

    // -- listings -----------------------------------------------------------
    pub fn create_listing(
        env: Env,
        seller: Address,
        price: i128,
        quantity: u32,
        metadata_uri: String,
        metadata_hash: BytesN<32>,
        logistics_partner: Option<Address>,
        logistics_fee: i128,
    ) -> Result<u32, Error> {
        seller.require_auth();
        if price <= 0 {
            return Err(Error::InvalidAmount);
        }
        if quantity == 0 {
            return Err(Error::InvalidAmount);
        }
        if logistics_fee < 0 || logistics_fee > price {
            return Err(Error::InvalidAmount);
        }
        if logistics_partner.is_none() && logistics_fee != 0 {
            return Err(Error::InvalidAmount);
        }
        if metadata_uri.len() > MAX_URI_LEN {
            return Err(Error::InvalidMetadata);
        }
        let now = env.ledger().timestamp();
        let id = Self::next_listing_id(&env);
        let listing = Listing {
            seller: seller.clone(),
            price,
            quantity,
            status: ListingStatus::Active,
            metadata_uri,
            metadata_hash,
            logistics_partner,
            logistics_fee,
            created_at: now,
            updated_at: now,
        };
        Self::put_listing(&env, id, &listing);
        env.events().publish(
            (soroban_sdk::symbol_short!("lst_new"), id),
            (seller, price, quantity),
        );
        Ok(id)
    }

    pub fn update_price(env: Env, seller: Address, listing_id: u32, price: i128) -> Result<(), Error> {
        seller.require_auth();
        let mut listing = Self::listing(&env, listing_id)?;
        if listing.seller != seller {
            return Err(Error::NotSeller);
        }
        if price <= 0 || price < listing.logistics_fee {
            return Err(Error::InvalidAmount);
        }
        listing.price = price;
        listing.updated_at = env.ledger().timestamp();
        Self::put_listing(&env, listing_id, &listing);
        Ok(())
    }

    pub fn cancel_listing(env: Env, seller: Address, listing_id: u32) -> Result<(), Error> {
        seller.require_auth();
        let mut listing = Self::listing(&env, listing_id)?;
        if listing.seller != seller {
            return Err(Error::NotSeller);
        }
        if listing.status != ListingStatus::Active {
            return Err(Error::ListingNotActive);
        }
        listing.status = ListingStatus::Cancelled;
        listing.updated_at = env.ledger().timestamp();
        Self::put_listing(&env, listing_id, &listing);
        Ok(())
    }

    pub fn get_listing(env: Env, listing_id: u32) -> Option<Listing> {
        env.storage().persistent().get(&DataKey::Listing(listing_id))
    }

    pub fn purchase(
        env: Env,
        buyer: Address,
        listing_id: u32,
        delivery_deadline: u64,
        max_price: i128,
        expected_metadata_hash: BytesN<32>,
    ) -> Result<u32, Error> {
        buyer.require_auth();
        let listing = Self::listing(&env, listing_id)?;
        if listing.status != ListingStatus::Active {
            return Err(Error::ListingNotActive);
        }
        if listing.quantity == 0 {
            return Err(Error::OutOfStock);
        }
        if listing.price > max_price {
            return Err(Error::PriceAboveMax);
        }
        if listing.metadata_hash != expected_metadata_hash {
            return Err(Error::MetadataMismatch);
        }
        if buyer == listing.seller {
            return Err(Error::InvalidParties);
        }
        Self::validate_deadline(&env, delivery_deadline)?;
        Self::transfer_in(&env, &buyer, listing.price)?;
        let escrow_id = Self::decrement_and_create(
            &env,
            listing_id,
            &buyer,
            delivery_deadline,
            listing.price,
        )?;
        env.events().publish(
            (soroban_sdk::symbol_short!("lst_buy"), listing_id, escrow_id),
            (buyer, listing.seller),
        );
        Ok(escrow_id)
    }

    /// Seller-quote purchase. Parity with `purchaseWithQuote`: the seller
    /// authorises this exact call (listing, buyer, quote price, expiry)
    /// with their Stellar key and a per-(listing, buyer) nonce is consumed,
    /// so a captured quote authorisation cannot be replayed by others.
    pub fn purchase_with_quote(
        env: Env,
        buyer: Address,
        listing_id: u32,
        delivery_deadline: u64,
        quote_price: i128,
        expires_at: u64,
    ) -> Result<u32, Error> {
        let listing = Self::listing(&env, listing_id)?;
        if listing.status != ListingStatus::Active {
            return Err(Error::ListingNotActive);
        }
        if listing.quantity == 0 {
            return Err(Error::OutOfStock);
        }
        if buyer == listing.seller {
            return Err(Error::InvalidParties);
        }
        if quote_price <= 0 || quote_price > listing.price {
            return Err(Error::PriceAboveMax);
        }
        if expires_at <= env.ledger().timestamp() {
            return Err(Error::QuoteExpired);
        }
        listing.seller.require_auth();
        buyer.require_auth();
        Self::validate_deadline(&env, delivery_deadline)?;
        // Consume the quote nonce before any state change beyond this point.
        let nonce_key = DataKey::QuoteNonce(listing_id, buyer.clone());
        let nonce: u32 = env.storage().persistent().get(&nonce_key).unwrap_or(0);
        env.storage().persistent().set(&nonce_key, &(nonce + 1));
        Self::transfer_in(&env, &buyer, quote_price)?;
        let escrow_id = Self::decrement_and_create(
            &env,
            listing_id,
            &buyer,
            delivery_deadline,
            quote_price,
        )?;
        env.events().publish(
            (soroban_sdk::symbol_short!("lst_buy"), listing_id, escrow_id),
            (buyer.clone(), listing.seller.clone()),
        );
        Ok(escrow_id)
    }

    // -- escrow lifecycle ---------------------------------------------------
    /// Direct escrow (parity with `Vault.createEscrow`, funded atomically).
    pub fn create_escrow(
        env: Env,
        buyer: Address,
        seller: Address,
        amount: i128,
        delivery_deadline: u64,
        logistics_partner: Option<Address>,
        logistics_amount: i128,
    ) -> Result<u32, Error> {
        buyer.require_auth();
        if buyer == seller {
            return Err(Error::InvalidParties);
        }
        if amount <= 0 || logistics_amount < 0 || logistics_amount > amount {
            return Err(Error::InvalidAmount);
        }
        Self::validate_deadline(&env, delivery_deadline)?;
        Self::transfer_in(&env, &buyer, amount)?;
        let id = Self::next_escrow_id(&env);
        let escrow = Self::new_escrow(
            &env, buyer.clone(), seller.clone(), amount, delivery_deadline,
            logistics_partner, logistics_amount,
        );
        Self::put_escrow(&env, id, &escrow);
        env.events().publish(
            (soroban_sdk::symbol_short!("esc_new"), id),
            (buyer, seller, amount),
        );
        Ok(id)
    }

    pub fn mark_delivered(env: Env, seller: Address, escrow_id: u32) -> Result<(), Error> {
        seller.require_auth();
        let mut e = Self::escrow(&env, escrow_id)?;
        if e.status != EscrowStatus::Funded {
            return Err(Error::InvalidStatus);
        }
        if e.seller != seller {
            return Err(Error::NotSeller);
        }
        e.delivered = true;
        Self::put_escrow(&env, escrow_id, &e);
        Ok(())
    }

    pub fn confirm_receipt(env: Env, buyer: Address, escrow_id: u32) -> Result<(), Error> {
        buyer.require_auth();
        let mut e = Self::escrow(&env, escrow_id)?;
        if e.status != EscrowStatus::Funded {
            return Err(Error::InvalidStatus);
        }
        if e.buyer != buyer {
            return Err(Error::NotBuyer);
        }
        e.fulfilled_confirmed = true;
        Self::put_escrow(&env, escrow_id, &e);
        Ok(())
    }

    pub fn attest_evidence(
        env: Env,
        verifier: Address,
        escrow_id: u32,
        evidence_hash: BytesN<32>,
    ) -> Result<(), Error> {
        verifier.require_auth();
        let mut e = Self::escrow(&env, escrow_id)?;
        if e.status != EscrowStatus::Funded {
            return Err(Error::InvalidStatus);
        }
        if !Self::verifier_registered(&env, verifier.clone()) {
            return Err(Error::NotVerifier);
        }
        let key = DataKey::VerifierAttested(escrow_id, verifier.clone());
        if env.storage().persistent().has(&key) {
            return Err(Error::AlreadyAttested);
        }
        env.storage().persistent().set(&key, &true);
        e.verifier_attest_count += 1;
        if e.verifier_attest_count >= Self::threshold(&env) {
            e.evidence_attested = true;
        }
        Self::put_escrow(&env, escrow_id, &e);
        env.events().publish(
            (soroban_sdk::symbol_short!("attested"), escrow_id),
            (verifier, evidence_hash),
        );
        Ok(())
    }

    pub fn attest_carrier(
        env: Env,
        carrier: Address,
        escrow_id: u32,
        tracking_number: String,
        status: String,
    ) -> Result<(), Error> {
        carrier.require_auth();
        let mut e = Self::escrow(&env, escrow_id)?;
        if e.status != EscrowStatus::Funded {
            return Err(Error::InvalidStatus);
        }
        if tracking_number.len() == 0 || tracking_number.len() > MAX_TRACKING_LEN {
            return Err(Error::BadStatus);
        }
        if status.len() == 0 || status.len() > MAX_STATUS_LEN {
            return Err(Error::BadStatus);
        }
        if e.logistics_partner.as_ref() != Some(&carrier) || !Self::carrier_registered(&env, carrier.clone()) {
            return Err(Error::NotCarrier);
        }
        let delivered = status == String::from_str(&env, "DELIVERED");
        e.carrier_delivered = delivered;
        if delivered {
            e.evidence_attested = true;
        }
        Self::put_escrow(&env, escrow_id, &e);
        env.events().publish(
            (soroban_sdk::symbol_short!("carrier"), escrow_id),
            (carrier, status),
        );
        Ok(())
    }

    pub fn release(env: Env, buyer: Address, escrow_id: u32) -> Result<(), Error> {
        buyer.require_auth();
        let mut e = Self::escrow(&env, escrow_id)?;
        if e.buyer != buyer {
            return Err(Error::NotBuyer);
        }
        if !Self::release_eligible(&env, &e) {
            return Err(Error::NotReleaseEligible);
        }
        e.status = EscrowStatus::Completed;
        Self::put_escrow(&env, escrow_id, &e);
        Self::settle_release(&env, &e)?;
        env.events().publish(
            (soroban_sdk::symbol_short!("released"), escrow_id),
            (e.seller.clone(), e.amount),
        );
        Ok(())
    }

    pub fn refund_after_deadline(env: Env, buyer: Address, escrow_id: u32) -> Result<(), Error> {
        buyer.require_auth();
        let mut e = Self::escrow(&env, escrow_id)?;
        if e.buyer != buyer {
            return Err(Error::NotBuyer);
        }
        if !Self::refundable(&env, &e) {
            return Err(Error::NotRefundable);
        }
        e.status = EscrowStatus::Refunded;
        Self::put_escrow(&env, escrow_id, &e);
        Self::credit(&env, &e.buyer.clone(), e.amount);
        env.events().publish(
            (soroban_sdk::symbol_short!("refunded"), escrow_id),
            (e.buyer.clone(), e.amount),
        );
        Ok(())
    }

    // -- disputes (board-address interface; panel port is a follow-up) -----
    pub fn raise_dispute(env: Env, escrow_id: u32) -> Result<(), Error> {
        Self::require_board(&env)?;
        let mut e = Self::escrow(&env, escrow_id)?;
        if e.status != EscrowStatus::Funded {
            return Err(Error::NotDisputable);
        }
        e.status = EscrowStatus::Disputed;
        Self::put_escrow(&env, escrow_id, &e);
        Ok(())
    }

    pub fn resolve_dispute(env: Env, escrow_id: u32, release_to_seller: bool) -> Result<(), Error> {
        Self::require_board(&env)?;
        let mut e = Self::escrow(&env, escrow_id)?;
        if e.status != EscrowStatus::Disputed {
            return Err(Error::InvalidStatus);
        }
        if release_to_seller {
            e.status = EscrowStatus::Completed;
            Self::put_escrow(&env, escrow_id, &e);
            Self::settle_release(&env, &e)?;
        } else {
            e.status = EscrowStatus::Refunded;
            Self::put_escrow(&env, escrow_id, &e);
            Self::credit(&env, &e.buyer.clone(), e.amount);
        }
        Ok(())
    }

    // -- credits / views ----------------------------------------------------
    pub fn withdraw_credits(env: Env, account: Address) -> Result<i128, Error> {
        account.require_auth();
        let amount = Self::credits(&env, account.clone());
        if amount <= 0 {
            return Err(Error::InvalidAmount);
        }
        env.storage().persistent().set(&DataKey::Credits(account.clone()), &0i128);
        let token_addr = Self::token(&env)?;
        token::Client::new(&env, &token_addr).transfer(
            &env.current_contract_address(),
            &account,
            &amount,
        );
        Ok(amount)
    }

    pub fn get_escrow(env: Env, escrow_id: u32) -> Option<Escrow> {
        env.storage().persistent().get(&DataKey::Escrow(escrow_id))
    }

    pub fn escrow_count(env: Env) -> u32 {
        env.storage().persistent().get(&DataKey::EscrowCount).unwrap_or(0)
    }

    pub fn listing_count(env: Env) -> u32 {
        env.storage().persistent().get(&DataKey::ListingCount).unwrap_or(0)
    }

    pub fn credits_of(env: Env, account: Address) -> i128 {
        Self::credits(&env, account)
    }

    pub fn is_release_eligible(env: Env, escrow_id: u32) -> bool {
        match Self::escrow(&env, escrow_id) {
            Ok(e) => Self::release_eligible(&env, &e),
            Err(_) => false,
        }
    }

    pub fn is_refundable(env: Env, escrow_id: u32) -> bool {
        match Self::escrow(&env, escrow_id) {
            Ok(e) => Self::refundable(&env, &e),
            Err(_) => false,
        }
    }

    pub fn is_verifier(env: Env, verifier: Address) -> bool {
        Self::verifier_registered(&env, verifier)
    }

    pub fn is_carrier(env: Env, carrier: Address) -> bool {
        Self::carrier_registered(&env, carrier)
    }

    pub fn quote_nonce(env: Env, listing_id: u32, buyer: Address) -> u32 {
        env.storage()
            .persistent()
            .get(&DataKey::QuoteNonce(listing_id, buyer))
            .unwrap_or(0)
    }

    // -- internal -----------------------------------------------------------
    fn owner(env: &Env) -> Result<Address, Error> {
        env.storage()
            .instance()
            .get(&DataKey::Owner)
            .ok_or(Error::NotInitialized)
    }

    fn token(env: &Env) -> Result<Address, Error> {
        env.storage()
            .instance()
            .get(&DataKey::Token)
            .ok_or(Error::NotInitialized)
    }

    fn threshold(env: &Env) -> u32 {
        let t: u32 = env.storage().instance().get(&DataKey::Threshold).unwrap_or(1);
        if t == 0 { 1 } else { t }
    }

    fn require_board(env: &Env) -> Result<Address, Error> {
        let board: Option<Address> = env
            .storage()
            .instance()
            .get(&DataKey::DisputeBoard)
            .unwrap_or(None);
        let board = board.ok_or(Error::NotDisputeBoard)?;
        board.require_auth();
        Ok(board)
    }

    fn verifier_registered(env: &Env, verifier: Address) -> bool {
        env.storage()
            .persistent()
            .get(&DataKey::IsVerifier(verifier))
            .unwrap_or(false)
    }

    fn carrier_registered(env: &Env, carrier: Address) -> bool {
        env.storage()
            .persistent()
            .get(&DataKey::IsCarrier(carrier))
            .unwrap_or(false)
    }

    fn credits(env: &Env, account: Address) -> i128 {
        env.storage()
            .persistent()
            .get(&DataKey::Credits(account))
            .unwrap_or(0)
    }

    fn credit(env: &Env, to: &Address, amount: i128) {
        if amount <= 0 {
            return;
        }
        let key = DataKey::Credits(to.clone());
        let balance = Self::credits(env, to.clone()) + amount;
        env.storage().persistent().set(&key, &balance);
        env.storage().persistent().extend_ttl(&key, 100, 10_000);
    }

    fn escrow(env: &Env, id: u32) -> Result<Escrow, Error> {
        env.storage()
            .persistent()
            .get(&DataKey::Escrow(id))
            .ok_or(Error::InvalidEscrow)
    }

    fn listing(env: &Env, id: u32) -> Result<Listing, Error> {
        env.storage()
            .persistent()
            .get(&DataKey::Listing(id))
            .ok_or(Error::ListingNotActive)
    }

    fn put_escrow(env: &Env, id: u32, e: &Escrow) {
        let key = DataKey::Escrow(id);
        env.storage().persistent().set(&key, e);
        env.storage().persistent().extend_ttl(&key, 100, 10_000);
    }

    fn put_listing(env: &Env, id: u32, l: &Listing) {
        let key = DataKey::Listing(id);
        env.storage().persistent().set(&key, l);
        env.storage().persistent().extend_ttl(&key, 100, 10_000);
    }

    fn next_escrow_id(env: &Env) -> u32 {
        let count: u32 = env.storage().persistent().get(&DataKey::EscrowCount).unwrap_or(0);
        env.storage().persistent().set(&DataKey::EscrowCount, &(count + 1));
        count
    }

    fn next_listing_id(env: &Env) -> u32 {
        let count: u32 = env.storage().persistent().get(&DataKey::ListingCount).unwrap_or(0);
        env.storage().persistent().set(&DataKey::ListingCount, &(count + 1));
        count
    }

    fn validate_deadline(env: &Env, deadline: u64) -> Result<(), Error> {
        let now = env.ledger().timestamp();
        if deadline < now + MIN_WINDOW || deadline > now + MAX_WINDOW {
            return Err(Error::InvalidDeadline);
        }
        Ok(())
    }

    fn transfer_in(env: &Env, from: &Address, amount: i128) -> Result<(), Error> {
        if amount <= 0 {
            return Err(Error::InvalidAmount);
        }
        let token_addr = Self::token(env)?;
        token::Client::new(env, &token_addr).transfer(
            from,
            &env.current_contract_address(),
            &amount,
        );
        Ok(())
    }

    fn new_escrow(
        env: &Env,
        buyer: Address,
        seller: Address,
        amount: i128,
        delivery_deadline: u64,
        logistics_partner: Option<Address>,
        logistics_amount: i128,
    ) -> Escrow {
        Escrow {
            buyer,
            seller,
            amount,
            delivery_deadline,
            created_at: env.ledger().timestamp(),
            status: EscrowStatus::Funded,
            delivered: false,
            fulfilled_confirmed: false,
            evidence_attested: false,
            logistics_partner,
            logistics_amount,
            carrier_delivered: false,
            fee_bps_snapshot: env.storage().instance().get(&DataKey::FeeBps).unwrap_or(0),
            treasury_snapshot: env
                .storage()
                .instance()
                .get(&DataKey::Treasury)
                .expect("initialized"),
            verifier_attest_count: 0,
        }
    }

    fn decrement_and_create(
        env: &Env,
        listing_id: u32,
        buyer: &Address,
        delivery_deadline: u64,
        paid: i128,
    ) -> Result<u32, Error> {
        let mut listing = Self::listing(env, listing_id)?;
        listing.quantity -= 1;
        if listing.quantity == 0 {
            listing.status = ListingStatus::Sold;
        }
        listing.updated_at = env.ledger().timestamp();
        Self::put_listing(env, listing_id, &listing);
        let id = Self::next_escrow_id(env);
        let escrow = Self::new_escrow(
            env,
            buyer.clone(),
            listing.seller.clone(),
            paid,
            delivery_deadline,
            listing.logistics_partner.clone(),
            listing.logistics_fee,
        );
        Self::put_escrow(env, id, &escrow);
        // Indexers need the exact paid amount (quote purchases differ from
        // the listing price), so purchases emit esc_new too, not just lst_buy.
        env.events().publish(
            (soroban_sdk::symbol_short!("esc_new"), id),
            (buyer.clone(), listing.seller.clone(), paid),
        );
        Ok(id)
    }

    fn release_eligible(env: &Env, e: &Escrow) -> bool {
        if e.status != EscrowStatus::Funded {
            return false;
        }
        if e.fulfilled_confirmed {
            return true;
        }
        // Proof only (parity with N-2): seller's claim alone is not enough.
        (e.carrier_delivered || e.evidence_attested) && env.ledger().timestamp() >= e.delivery_deadline
    }

    fn refundable(env: &Env, e: &Escrow) -> bool {
        if e.status != EscrowStatus::Funded {
            return false;
        }
        if e.evidence_attested || e.carrier_delivered {
            return false;
        }
        env.ledger().timestamp() >= e.delivery_deadline
    }

    fn settle_release(env: &Env, e: &Escrow) -> Result<(), Error> {
        let goods = e.amount - e.logistics_amount;
        if goods < 0 {
            return Err(Error::InvalidAmount);
        }
        // Carrier paid only on proven delivery; otherwise logistics refunded.
        if e.logistics_amount > 0 {
            if e.carrier_delivered {
                if let Some(partner) = &e.logistics_partner {
                    Self::credit(env, partner, e.logistics_amount);
                } else {
                    Self::credit(env, &e.buyer, e.logistics_amount);
                }
            } else {
                Self::credit(env, &e.buyer, e.logistics_amount);
            }
        }
        let fee = goods
            .checked_mul(e.fee_bps_snapshot as i128)
            .ok_or(Error::InvalidAmount)?
            / 10_000;
        if fee > 0 {
            let board: Option<Address> = env
                .storage()
                .instance()
                .get(&DataKey::DisputeBoard)
                .unwrap_or(None);
            let (treasury_share, board_share) = match &board {
                Some(_) => {
                    let t = fee * TREASURY_SHARE_BPS / 10_000;
                    (t, fee - t)
                }
                None => (fee, 0),
            };
            Self::credit(env, &e.treasury_snapshot, treasury_share);
            if let Some(board_addr) = &board {
                Self::credit(env, board_addr, board_share);
            }
        }
        Self::credit(env, &e.seller, goods - fee);
        Ok(())
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use soroban_sdk::{
        testutils::{Address as _, Ledger as _},
        token::{Client as TokenClient, StellarAssetClient},
        BytesN,
    };

    const DAY: u64 = 86_400;
    const T0: u64 = 1_700_000_000;

    struct Ctx {
        env: Env,
        core: SweeftCoreClient<'static>,
        token: TokenClient<'static>,
        owner: Address,
        buyer: Address,
        seller: Address,
        carrier: Address,
        verifier: Address,
        treasury: Address,
        board: Address,
    }

    fn hash(env: &Env, b: u8) -> BytesN<32> {
        BytesN::from_array(env, &[b; 32])
    }

    fn setup() -> Ctx {
        let env = Env::default();
        env.mock_all_auths();
        env.ledger().with_mut(|l| l.timestamp = T0);
        let owner = Address::generate(&env);
        let buyer = Address::generate(&env);
        let seller = Address::generate(&env);
        let carrier = Address::generate(&env);
        let verifier = Address::generate(&env);
        let treasury = Address::generate(&env);
        let board = Address::generate(&env);
        let token_contract = env.register_stellar_asset_contract_v2(owner.clone());
        let token_id = token_contract.address();
        let token = TokenClient::new(&env, &token_id);
        StellarAssetClient::new(&env, &token_id).mint(&buyer, &100_000);
        let core_id = env.register(SweeftCore, ());
        let core = SweeftCoreClient::new(&env, &core_id);
        core.init(&owner, &token_id, &treasury, &Some(board.clone()), &200, &1);
        Ctx { env, core, token, owner, buyer, seller, carrier, verifier, treasury, board }
    }

    fn make_listing(c: &Ctx) -> u32 {
        c.core.create_listing(
            &c.seller,
            &1_000,
            &5,
            &String::from_str(&c.env, "ipfs://meta/1"),
            &hash(&c.env, 1),
            &Some(c.carrier.clone()),
            &100,
        )
    }

    fn buy(c: &Ctx, listing: u32) -> u32 {
        c.core.purchase(
            &c.buyer,
            &listing,
            &(T0 + 7 * DAY),
            &1_000,
            &hash(&c.env, 1),
        )
    }

    #[test]
    fn purchase_moves_tokens_and_creates_funded_escrow() {
        let c = setup();
        c.core.register_carrier(&c.carrier);
        let listing = make_listing(&c);
        let before = c.token.balance(&c.buyer);
        let esc = buy(&c, listing);
        let e = c.core.get_escrow(&esc).unwrap();
        assert_eq!(e.status, EscrowStatus::Funded);
        assert_eq!(e.amount, 1_000);
        assert_eq!(e.logistics_amount, 100);
        assert_eq!(before - c.token.balance(&c.buyer), 1_000);
        assert_eq!(c.token.balance(&c.core.get_escrow(&esc).unwrap().seller.clone()), 0);
        // quantity decremented
        assert_eq!(c.core.get_listing(&listing).unwrap().quantity, 4);
    }

    #[test]
    fn release_after_buyer_confirm_charges_two_percent_and_credits() {
        let c = setup();
        c.core.register_carrier(&c.carrier);
        let listing = make_listing(&c);
        let esc = buy(&c, listing);
        // Not eligible before confirm/proof.
        assert_eq!(
            c.core.try_release(&c.buyer, &esc),
            Err(Ok(Error::NotReleaseEligible))
        );
        c.core.confirm_receipt(&c.buyer, &esc);
        c.core.release(&c.buyer, &esc);
        // goods = 900, fee = 18 (2%), seller = 882; logistics refunded to buyer (no carrier proof)
        assert_eq!(c.core.credits_of(&c.seller), 882);
        assert_eq!(c.core.credits_of(&c.buyer), 100);
        assert_eq!(c.core.credits_of(&c.treasury), 12); // 70% of 18, rounded down
        assert_eq!(c.core.credits_of(&c.board), 6);
        let withdrawn = c.core.withdraw_credits(&c.seller);
        assert_eq!(withdrawn, 882);
        assert_eq!(c.token.balance(&c.seller), 882);
    }

    #[test]
    fn refund_after_deadline_without_proof() {
        let c = setup();
        let esc = c.core.create_escrow(
            &c.buyer, &c.seller, &500, &(T0 + 2 * DAY), &None, &0,
        );
        assert_eq!(
            c.core.try_refund_after_deadline(&c.buyer, &esc),
            Err(Ok(Error::NotRefundable))
        );
        c.env.ledger().with_mut(|l| l.timestamp = T0 + 3 * DAY);
        c.core.refund_after_deadline(&c.buyer, &esc);
        assert_eq!(c.core.credits_of(&c.buyer), 500);
    }

    #[test]
    fn carrier_delivered_is_proof_and_pays_carrier() {
        let c = setup();
        c.core.register_carrier(&c.carrier);
        let listing = make_listing(&c);
        let esc = buy(&c, listing);
        c.core.attest_carrier(
            &c.carrier, &esc,
            &String::from_str(&c.env, "TRK-1"),
            &String::from_str(&c.env, "DELIVERED"),
        );
        assert!(!c.core.is_refundable(&esc));
        c.env.ledger().with_mut(|l| l.timestamp = T0 + 8 * DAY);
        assert!(c.core.is_release_eligible(&esc));
        c.core.release(&c.buyer, &esc);
        assert_eq!(c.core.credits_of(&c.carrier), 100);
        assert_eq!(c.core.credits_of(&c.seller), 882);
    }

    #[test]
    fn verifier_attestation_blocks_refund_and_quote_purchase_works() {
        let c = setup();
        c.core.register_carrier(&c.carrier);
        c.core.register_verifier(&c.verifier);
        let listing = make_listing(&c);
        let esc = c.core.purchase_with_quote(
            &c.buyer, &listing, &(T0 + 7 * DAY), &900, &(T0 + DAY),
        );
        assert_eq!(c.core.get_escrow(&esc).unwrap().amount, 900);
        assert_eq!(c.core.quote_nonce(&listing, &c.buyer), 1);
        c.core.attest_evidence(&c.verifier, &esc, &hash(&c.env, 7));
        c.env.ledger().with_mut(|l| l.timestamp = T0 + 8 * DAY);
        assert!(!c.core.is_refundable(&esc));
        // duplicate attestation by same verifier rejected
        assert_eq!(
            c.core.try_attest_evidence(&c.verifier, &esc, &hash(&c.env, 8)),
            Err(Ok(Error::AlreadyAttested))
        );
    }

    #[test]
    fn dispute_freeze_and_resolve_to_buyer() {
        let c = setup();
        let esc = c.core.create_escrow(
            &c.buyer, &c.seller, &500, &(T0 + 2 * DAY), &None, &0,
        );
        c.core.raise_dispute(&esc);
        c.core.resolve_dispute(&esc, &false);
        assert_eq!(c.core.get_escrow(&esc).unwrap().status, EscrowStatus::Refunded);
        assert_eq!(c.core.credits_of(&c.buyer), 500);
    }

    #[test]
    fn wrong_payment_and_bad_deadline_rejected() {
        let c = setup();
        let listing = make_listing(&c);
        assert_eq!(
            c.core.try_purchase(&c.buyer, &listing, &(T0 + 7 * DAY), &999, &hash(&c.env, 1)),
            Err(Ok(Error::PriceAboveMax))
        );
        assert_eq!(
            c.core.try_purchase(&c.buyer, &listing, &(T0 + 60 * 60), &1_000, &hash(&c.env, 1)),
            Err(Ok(Error::InvalidDeadline))
        );
        assert_eq!(
            c.core.try_purchase(&c.buyer, &listing, &(T0 + 7 * DAY), &1_000, &hash(&c.env, 9)),
            Err(Ok(Error::MetadataMismatch))
        );
    }
}
