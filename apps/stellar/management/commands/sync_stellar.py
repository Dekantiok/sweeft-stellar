"""Print the event-sourced Sweeft projection from Soroban RPC.

Stateless Phase-3 sync: folds contract events from --start-ledger into
listing/escrow projections and prints JSON. Persisting projections into
Django models (and scheduling this) is the immediate follow-up; the
folding logic in integrations.stellar.indexer is the shared core.
"""

import json

from django.core.management.base import BaseCommand, CommandError

from integrations.stellar.client import rpc_contract_events_paginated
from integrations.stellar.indexer import project_events


class Command(BaseCommand):
    help = "Fold SweeftCore Soroban events into listing/escrow projections (JSON to stdout)."

    def add_arguments(self, parser):
        parser.add_argument("--start-ledger", type=int, required=True)
        parser.add_argument("--limit", type=int, default=1000)

    def handle(self, *args, **options):
        try:
            events = rpc_contract_events_paginated(
                start_ledger=options["start_ledger"], page_limit=options["limit"]
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        projected = project_events(events)
        self.stdout.write(
            json.dumps(
                {
                    "start_ledger": options["start_ledger"],
                    "events": len(events),
                    "listings": projected.listings,
                    "escrows": projected.escrows,
                },
                indent=2,
                sort_keys=True,
            )
        )
