/**
 * Sweeft Stellar wallet helper (Varial, formerly Freighter).
 *
 * The browser wallet authorises Soroban calls. Backend builds unsigned XDR envelopes;
 * the wallet signs them; the signed envelope is submitted to Soroban RPC.
 *
 * Uses the vendored @stellar/varial-sdk bridge (window.SweeftVarialSdk), which
 * talks to the Varial extension via its content script. Also falls back to a
 * legacy injected window.freighterApi object from older Freighter extensions.
 *
 * Usage:
 *   const wallet = window.SweeftStellar;
 *   if (!wallet.isInstalled()) { show install-Varial message }
 *   const { address } = await wallet.connect();
 *   const signedXdr = await wallet.signTransaction(unsignedXdr);
 */
(function () {
  "use strict";

  var NETWORK_PASSPHRASES = {
    testnet: "Test SDF Network ; September 2015",
    mainnet: "Public Global Stellar Network ; September 2015",
  };

  var connectedAddress = "";

  function sdk() {
    return window.SweeftVarialSdk || null;
  }

  function legacyApi() {
    var legacy = window.SweeftLegacyFreighterApi || null;
    if (!legacy && window.freighterApi && window.freighterApi !== sdk()) {
      legacy = window.freighterApi;
    }
    return legacy;
  }

  function api() {
    return legacyApi() || sdk();
  }

  function isInstalled() {
    return !!api();
  }

  /** Async check that the extension is actually present and responding. */
  async function isAvailable() {
    if (legacyApi()) return true;
    var current = sdk();
    if (!current) return false;
    if (window.freighter === true) return true;
    if (typeof current.isConnected !== "function") return true;
    try {
      var result = await current.isConnected();
      return !!(result && result.isConnected && !result.error);
    } catch (e) {
      return false;
    }
  }

  function errorMessage(err, fallback) {
    if (!err) return fallback;
    if (typeof err === "string") return err;
    return err.message || fallback;
  }

  /** Prompt the user to connect; resolves with their public key. */
  async function connect() {
    var current = api();
    if (!(await isAvailable())) {
      throw new Error(
        "Varial is not installed or is not responding. Install the Varial wallet extension (formerly Freighter), reload this page, then retry."
      );
    }
    var result = await current.requestAccess();
    if (result && result.error) {
      throw new Error(errorMessage(result.error, "Varial rejected the connection request."));
    }
    var address = result && (result.address || result.publicKey);
    if (!address) {
      var keyResult = typeof current.getAddress === "function"
        ? await current.getAddress()
        : await current.getPublicKey();
      if (keyResult && keyResult.error) {
        throw new Error(errorMessage(keyResult.error, "Varial did not return an account address."));
      }
      address = keyResult && (keyResult.address || keyResult.publicKey);
    }
    if (!address) {
      throw new Error("Varial did not return an account address.");
    }
    connectedAddress = address;
    return { address: address };
  }

  /** Ask the wallet to sign an unsigned transaction XDR envelope. */
  async function signTransaction(unsignedXdr, network) {
    var current = api();
    if (!current) {
      throw new Error("Varial is not installed.");
    }
    if (!(await isAvailable())) {
      throw new Error("Varial is not installed or is not responding.");
    }
    var passphrase = NETWORK_PASSPHRASES[network || "testnet"];
    var options = { networkPassphrase: passphrase };
    if (connectedAddress) options.address = connectedAddress;
    var result = await current.signTransaction(unsignedXdr, options);
    if (result && result.error) {
      throw new Error(errorMessage(result.error, "Varial rejected the signature request."));
    }
    var signed = result && (result.signedTxXdr || result.signedTransaction);
    if (!signed) {
      throw new Error("Varial did not return a signed transaction.");
    }
    return signed;
  }

  window.SweeftStellar = {
    isInstalled: isInstalled,
    isAvailable: isAvailable,
    connect: connect,
    signTransaction: signTransaction,
    networkPassphrase: function (network) {
      return NETWORK_PASSPHRASES[network || "testnet"];
    },
  };
})();
