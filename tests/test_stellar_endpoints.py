"""Stellar endpoint + arg-encoding tests (RPC mocked; no network/DB)."""

import os
from unittest import mock

from django.test import Client, SimpleTestCase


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
