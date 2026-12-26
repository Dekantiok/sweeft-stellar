"""Stellar endpoint + UI + arg-encoding tests (RPC mocked; no network/DB)."""

import json
import os
from unittest import mock

from django.test import Client, SimpleTestCase

SELLER = "GDX3MRH4MGHTF4STPP7K5LPQFK4WSVTDBRD7TBRL6WQLTUPFTEEVJTED"


class StellarHealthTests(SimpleTestCase):
    def test_health_ok_when_rpc_healthy(self):
        with mock.patch(
            "apps.stellar.views.rpc_health",
            return_value={"status": "healthy", "latest_ledger": 100, "oldest_ledger": 1},
        ):
            resp = Client().get("/stellar/health/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["network"], "testnet")

    def test_health_502_when_rpc_down(self):
        with mock.patch(
            "apps.stellar.views.rpc_health", side_effect=RuntimeError("boom")
        ):
            resp = Client().get("/stellar/health/")
        self.assertEqual(resp.status_code, 502)
        self.assertFalse(resp.json()["ok"])


class StellarProjectionTests(SimpleTestCase):
    def test_projection_requires_start_ledger(self):
        resp = Client().get("/stellar/projection/")
        self.assertEqual(resp.status_code, 400)

    def test_projection_empty_events(self):
        with mock.patch("apps.stellar.views.rpc_contract_events", return_value=[]):
            resp = Client().get("/stellar/projection/?start_ledger=100")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["events"], 0)
        self.assertEqual(data["listings"], {})
        self.assertEqual(data["escrows"], {})


class StellarEscrowReadTests(SimpleTestCase):
    def test_escrow_detail_requires_source_address(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STELLAR_READ_SOURCE_ADDRESS", None)
            resp = Client().get("/stellar/escrow/0/")
        self.assertEqual(resp.status_code, 400)

    def test_escrow_detail_normalizes_result(self):
        fake = {
            "status": ["Completed"],
            "amount": 10000000,
            "buyer": "GAYA64S7WRLQVV7VNMKGFYQFSVTCNNDPODSTTKIHLKHKN7P2HA2MMI54",
        }
        with mock.patch.dict(
            os.environ,
            {"STELLAR_READ_SOURCE_ADDRESS": "GDX3MRH4MGHTF4STPP7K5LPQFK4WSVTDBRD7TBRL6WQLTUPFTEEVJTED"},
        ), mock.patch(
            "integrations.stellar.transactions.simulate_read", return_value=fake
        ):
            resp = Client().get("/stellar/escrow/0/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["escrow"]["status"], "Completed")


class UiPageTests(SimpleTestCase):
    def test_home_renders_empty_state(self):
        with mock.patch(
            "apps.stellar.views.rpc_health",
            return_value={"status": "healthy", "latest_ledger": 100, "oldest_ledger": 1},
        ), mock.patch("apps.stellar.views.rpc_contract_events_paginated", return_value=[]):
            resp = Client().get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "No listings yet")
        self.assertContains(resp, "Connect Freighter")

    def test_sell_page_renders_form(self):
        resp = Client().get("/sell/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="sell-form"')

    def test_listing_without_read_source_shows_setup_error(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STELLAR_READ_SOURCE_ADDRESS", None)
            resp = Client().get("/listings/0/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "STELLAR_READ_SOURCE_ADDRESS is not set")


class PrepareSubmitApiTests(SimpleTestCase):
    def _post_prepare(self, payload):
        return Client().post(
            "/api/stellar/prepare/", data=json.dumps(payload), content_type="application/json"
        )

    def test_prepare_rejects_disallowed_function(self):
        resp = self._post_prepare({"source": SELLER, "function": "init", "args": {}})
        self.assertEqual(resp.status_code, 400)

    def test_prepare_withdraw_credits(self):
        with mock.patch("apps.stellar.views.prepare_invoke", return_value="AAAA-BBBB"):
            resp = self._post_prepare(
                {"source": SELLER, "function": "withdraw_credits", "args": {}}
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["xdr"], "AAAA-BBBB")

    def test_prepare_rejects_bad_amounts(self):
        resp = self._post_prepare({
            "source": SELLER,
            "function": "create_listing",
            "args": {
                "price_xlm": "0",
                "quantity": 1,
                "metadata_uri": "x",
                "metadata_hash": "00" * 32,
            },
        })
        self.assertEqual(resp.status_code, 400)

    def test_submit_returns_hash(self):
        with mock.patch(
            "apps.stellar.views.submit_signed",
            return_value={"hash": "abc123", "status": "PENDING", "error_result_xdr": None},
        ):
            resp = Client().post(
                "/api/stellar/submit/",
                data=json.dumps({"signed_xdr": "AAAA"}),
                content_type="application/json",
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["hash"], "abc123")


class ArgEncodingTests(SimpleTestCase):
    def test_option_address_encoding(self):
        """Protocol/SDK 30: Option = inner value / SCV_VOID (not vec)."""
        from stellar_sdk.xdr import SCValType

        from integrations.stellar.transactions import arg_option_address

        addr = "GDA6I6T6JRIE4MJFA3LNAYQQZPV5275ZS6OKK4KLZTUM2LQSJKXIRUAH"
        self.assertEqual(arg_option_address(addr).type, SCValType.SCV_ADDRESS)
        self.assertEqual(arg_option_address(None).type, SCValType.SCV_VOID)

    def test_bytes32_arg_requires_32_bytes(self):
        from integrations.stellar.transactions import arg_bytes32_hex

        with self.assertRaises(ValueError):
            arg_bytes32_hex("00" * 31)
        from stellar_sdk.scval import from_bytes

        self.assertEqual(from_bytes(arg_bytes32_hex("00" * 32)), b"\x00" * 32)
