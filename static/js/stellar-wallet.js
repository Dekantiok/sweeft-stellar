/**
 * Sweeft Stellar wallet helper (Freighter).
 *
 * Replaces the QoreX native flow (static/js/sweeft-wallet.js) for the
 * Stellar build: the browser wallet authorises Soroban calls instead of
 * producing ML-DSA-87 signatures. Backend builds unsigned XDR envelopes;
 * Freighter signs them; the signed envelope is submitted to Soroban RPC.
 *
 * Usage:
 *   const wallet = window.SweeftStellar;
 *   if (!wallet.isInstalled()) { show install-Freighter message }
 *   const { address } = await wallet.connect();
 *   const signedXdr = await wallet.signTransaction(unsignedXdr);
 */
(function () {
  "use strict";

  var NETWORK_PASSPHRASES = {
    testnet: "Test SDF Network ; September 2015",
    mainnet: "Public Global Stellar Network ; September 2015",
  };

  function api() {
    return window.freighterApi || null;
  }

  function isInstalled() {
    return !!api();
  }

  /** Prompt the user to connect; resolves with their public key. */
  async function connect() {
    if (!isInstalled()) {
      throw new Error("Freighter is not installed. Please install the Freighter wallet extension.");
    }
    var result = await api().requestAccess();
    var address = result && result.address;
    if (!address) {
      var keyResult = await api().getPublicKey();
      address = keyResult && keyResult.publicKey;
    }
    if (!address) {
      throw new Error("Freighter did not return an account address.");
    }
    return { address: address };
  }

  /** Ask Freighter to sign an unsigned transaction XDR envelope. */
  async function signTransaction(unsignedXdr, network) {
    if (!isInstalled()) {
      throw new Error("Freighter is not installed.");
    }
    var passphrase = NETWORK_PASSPHRASES[network || "testnet"];
    var result = await api().signTransaction(unsignedXdr, {
      networkPassphrase: passphrase,
    });
    return result && result.signedTxXdr;
  }

  window.SweeftStellar = {
    isInstalled: isInstalled,
    connect: connect,
    signTransaction: signTransaction,
    networkPassphrase: function (network) {
      return NETWORK_PASSPHRASES[network || "testnet"];
    },
  };
})();
