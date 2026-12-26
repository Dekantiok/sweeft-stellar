/**
 * Sweeft UI actions: connect Freighter -> server prepares XDR -> Freighter
 * signs -> server submits -> poll Soroban RPC until final.
 */
(function () {
  "use strict";

  var ADDRESS_KEY = "sweeftStellarAddress";

  function statusEl() { return document.getElementById("action-status"); }
  function setStatus(msg) {
    var el = statusEl();
    if (el) el.textContent = msg; else if (msg) alert(msg);
  }
  function csrfToken() {
    var el = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return el ? el.value : "";
  }
  function short(addr) { return addr ? addr.slice(0, 6) + "…" + addr.slice(-4) : ""; }
  function storedAddress() { return localStorage.getItem(ADDRESS_KEY) || ""; }

  function refreshWalletUI() {
    var addr = storedAddress();
    var label = document.getElementById("wallet-address");
    var btn = document.getElementById("wallet-btn");
    if (label) label.textContent = addr ? short(addr) : "";
    if (btn) btn.textContent = addr ? "Wallet " + short(addr) : "Connect Freighter";
  }

  async function connectWallet() {
    if (!window.SweeftStellar || !window.SweeftStellar.isInstalled()) {
      throw new Error("Freighter is not installed. Install the Freighter wallet extension, then retry.");
    }
    var result = await window.SweeftStellar.connect();
    localStorage.setItem(ADDRESS_KEY, result.address);
    refreshWalletUI();
    return result.address;
  }

  async function ensureAddress() {
    var addr = storedAddress();
    if (addr) return addr;
    setStatus("Connecting Freighter…");
    return connectWallet();
  }

  async function postJSON(url, payload) {
    var resp = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken(),
      },
      body: JSON.stringify(payload),
    });
    var data = await resp.json().catch(function () { return {}; });
    if (!resp.ok) throw new Error(data.error || ("Request failed (" + resp.status + ")"));
    return data;
  }

  async function pollTx(hash) {
    for (var i = 0; i < 20; i++) {
      var resp = await fetch("/api/stellar/tx/" + encodeURIComponent(hash) + "/");
      var data = await resp.json();
      if (data.status === "SUCCESS") return data;
      if (data.status === "FAILED") throw new Error("Transaction failed on-chain (hash " + hash + ")");
      setStatus("Transaction " + hash.slice(0, 12) + "… status: " + data.status + " — waiting…");
      await new Promise(function (r) { setTimeout(r, 3000); });
    }
    throw new Error("Timed out waiting for transaction " + hash);
  }

  async function prepareSignSubmit(fn, args, onDone) {
    var source = await ensureAddress();
    setStatus("Preparing " + fn + "…");
    var prepared = await postJSON("/api/stellar/prepare/", {
      source: source, function: fn, args: args,
    });
    setStatus("Approve the transaction in Freighter…");
    var signed = await window.SweeftStellar.signTransaction(
      prepared.xdr, window.SWEEFT_NETWORK || "testnet"
    );
    setStatus("Submitting…");
    var submitted = await postJSON("/api/stellar/submit/", { signed_xdr: signed });
    if (!submitted.hash) throw new Error("No transaction hash returned");
    await pollTx(submitted.hash);
    setStatus("Done. Tx " + submitted.hash);
    if (onDone) onDone(submitted.hash);
    else window.location.reload();
  }

  function val(id) {
    var el = document.getElementById(id);
    return el ? el.value.trim() : "";
  }

  async function sha256Hex(text) {
    var buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.from(new Uint8Array(buf)).map(function (b) {
      return b.toString(16).padStart(2, "0");
    }).join("");
  }

  function guard(promise) {
    promise.catch(function (err) { setStatus("Error: " + err.message); });
  }

  document.addEventListener("DOMContentLoaded", function () {
    refreshWalletUI();
    var walletBtn = document.getElementById("wallet-btn");
    if (walletBtn) walletBtn.addEventListener("click", function () {
      guard(connectWallet().then(function () { setStatus("Wallet connected."); }));
    });
    document.querySelectorAll("[data-connect]").forEach(function (el) {
      el.addEventListener("click", function () {
        guard(connectWallet().then(function () { setStatus("Wallet connected."); }));
      });
    });

    document.querySelectorAll(".action-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var fn = btn.getAttribute("data-fn");
        var escrowId = btn.getAttribute("data-escrow-id");
        var args = {};
        if (escrowId) args.escrow_id = parseInt(escrowId, 10);
        if (fn === "attest_carrier") {
          args.tracking_number = val("f-tracking");
          args.status = val("f-carrier-status") || "DELIVERED";
          if (!args.tracking_number) { setStatus("Error: enter a tracking number."); return; }
        }
        if (fn === "attest_evidence") {
          args.evidence_hash = val("f-evidence-hash").replace(/^0x/, "");
          if (!/^[0-9a-fA-F]{64}$/.test(args.evidence_hash)) {
            setStatus("Error: evidence hash must be 64 hex characters."); return;
          }
        }
        guard(prepareSignSubmit(fn, args));
      });
    });

    var buyBtn = document.getElementById("buy-btn");
    if (buyBtn) buyBtn.addEventListener("click", function () {
      guard(prepareSignSubmit("purchase", {
        listing_id: parseInt(buyBtn.getAttribute("data-listing-id"), 10),
        max_price_xlm: val("buy-max-price"),
        deadline_days: parseInt(val("buy-deadline") || "7", 10),
        expected_metadata_hash: buyBtn.getAttribute("data-metadata-hash"),
      }, function () { window.location.href = "/"; }));
    });

    var sellForm = document.getElementById("sell-form");
    if (sellForm) sellForm.addEventListener("submit", function (ev) {
      ev.preventDefault();
      guard((async function () {
        var source = await ensureAddress();
        var title = val("f-title");
        var uri = val("f-uri") || title;
        var hash = await sha256Hex(title + "\n" + uri);
        await prepareSignSubmit("create_listing", {
          seller: source,
          price_xlm: val("f-price"),
          quantity: parseInt(val("f-qty") || "1", 10),
          metadata_uri: uri,
          metadata_hash: hash,
          logistics_partner: val("f-carrier") || null,
          logistics_fee_xlm: val("f-carrier-fee") || "0",
        }, function () { window.location.href = "/"; });
      })());
    });
  });

  window.SweeftActions = { connectWallet: connectWallet, prepareSignSubmit: prepareSignSubmit };
})();
