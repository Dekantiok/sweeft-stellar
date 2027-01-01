# AI Agent Progress Log

Running log of work done by AI agents on this repo. Append a new entry after
each session (date, what changed, verification, open items). Keep entries short
and factual.

## 2027-01-01 — Local setup + Varial wallet support

- **Setup:** created `.venv` (Python 3.10; repo pins 3.12), installed
  `requirements.txt`, migrated SQLite via `config.settings.demo`, synced live
  Soroban testnet events (7 events → 2 listings, 2 escrows).
- **Tests:** `DJANGO_SETTINGS_MODULE=config.settings.demo .venv/bin/python manage.py test`
  → 23 passed.
- **Issue:** user installed the Varial wallet extension (Varial is the new name
  for Freighter) and the UI could not connect. The app checked for the old
  injected `window.freighterApi` object, which current Varial no longer exposes.
- **Fix:**
  - Vendored `@stellar/varial-sdk` 7.0.0 under `static/js/vendor/`
    (exposed as `window.SweeftVarialSdk` so it doesn't collide with legacy globals).
  - Updated `static/js/stellar-wallet.js` to use the SDK bridge, check
    availability, surface errors, and keep a legacy `window.freighterApi` fallback.
  - Updated wallet labels/strings and templates from Freighter to Varial.
  - Updated the home-page test expectation to `Connect Varial`.
- **Verification:** 23 Django tests pass; Node simulation of the Varial
  content-script message bridge passes availability, connect, and signTransaction.
- **Open items:** real in-browser Freighter/Varial signing prompt not exercised
  in this environment; Rust contract tests not run; docs still use "Freighter"
  in places (could be updated to "Varial (formerly Freighter)").
