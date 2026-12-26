"""Stellar endpoint + UI + arg-encoding tests (RPC mocked; no network/DB)."""

import json
import os
from unittest import mock

from django.test import Client, SimpleTestCase, TestCase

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


class UiPageTests(TestCase):
    # TestCase (not SimpleTestCase): the home view checks the DB projection
    # first and falls back to live RPC when it is empty.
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


class SyncPersistenceTests(TestCase):
    """sync_projection folds encoded RPC events into DB rows idempotently."""

    @staticmethod
    def _event(ledger, topics, value):
        from types import SimpleNamespace

        from stellar_sdk.scval import to_symbol, to_uint32

        encoded_topics = []
        for topic in topics:
            sv = to_symbol(topic) if isinstance(topic, str) else to_uint32(topic)
            encoded_topics.append(sv.to_xdr())
        return SimpleNamespace(
            ledger=ledger,
            topic=encoded_topics,
            value=value.to_xdr(),
            transaction_hash="deadbeef",
            contract_id="CAORKYNZNN7W7I7JW4U2IOMBCOAIFX7KT6XWO7CR6MFEJ65IKBWW4XNW",
            id=f"{ledger}-0",
        )

    def _events(self):
        from stellar_sdk.scval import to_address, to_int128, to_uint32, to_vec

        buyer = "GAYA64S7WRLQVV7VNMKGFYQFSVTCNNDPODSTTKIHLKHKN7P2HA2MMI54"
        return [
            self._event(
                100, ["lst_new", 0],
                to_vec([to_address(SELLER), to_int128(10000000), to_uint32(5)]),
            ),
            self._event(
                101, ["esc_new", 0],
                to_vec([to_address(buyer), to_address(SELLER), to_int128(10000000)]),
            ),
            self._event(
                102, ["lst_buy", 0, 0],
                to_vec([to_address(buyer), to_address(SELLER)]),
            ),
            self._event(
                103, ["released", 0],
                to_vec([to_address(SELLER), to_int128(10000000)]),
            ),
        ]

    def test_sync_persists_and_cursor_prevents_double_apply(self):
        from apps.stellar.models import StellarEscrow, StellarListing, SyncState
        from apps.stellar.sync import sync_projection

        with mock.patch(
            "apps.stellar.sync.rpc_contract_events_paginated", return_value=self._events()
        ), mock.patch(
            "apps.stellar.sync.rpc_health",
            return_value={"status": "healthy", "latest_ledger": 200, "oldest_ledger": 1},
        ):
            summary = sync_projection()
            self.assertEqual(summary["events"], 4)
            self.assertEqual(summary["cursor"], 103)
            # Second run (mock now returns nothing new) must not change rows.
            with mock.patch(
                "apps.stellar.sync.rpc_contract_events_paginated", return_value=[]
            ):
                sync_projection()

        listing = StellarListing.objects.get(external_id=0)
        self.assertEqual(listing.quantity_remaining, 4)
        self.assertEqual(listing.escrow_ids, [0])
        escrow = StellarEscrow.objects.get(external_id=0)
        self.assertEqual(escrow.status, "Completed")
        self.assertEqual(SyncState.get_solo().last_ledger, 103)

    def test_home_reads_from_db_once_synced(self):
        from apps.stellar.models import StellarListing, SyncState
        from apps.stellar.sync import sync_projection

        StellarListing.objects.create(
            external_id=7, seller=SELLER, price=20000000, quantity=3,
            quantity_remaining=3, status="Active",
        )
        state = SyncState.get_solo()
        state.last_ledger = 555
        state.save()
        with mock.patch(
            "apps.stellar.views.rpc_contract_events_paginated",
            side_effect=AssertionError("home must not fetch events when DB is populated"),
        ):
            resp = Client().get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Listing #7")
        self.assertContains(resp, "ledger 555")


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
