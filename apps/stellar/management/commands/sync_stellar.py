"""Fold new SweeftCore Soroban events into the DB projections.

Idempotent and cursor-based (see apps/stellar/sync.py): safe to run on a
schedule (e.g. every few minutes via cron / Render Cron / systemd timer):

    */5 * * * *  python manage.py sync_stellar

Options: --start-ledger N (override cursor), --reset (wipe projections
and resync from the oldest retained ledger), --limit (RPC page size).
"""

import json

from django.core.management.base import BaseCommand, CommandError

from apps.stellar.sync import reset_projection, sync_projection


class Command(BaseCommand):
    help = "Sync SweeftCore events into DB listing/escrow projections."

    def add_arguments(self, parser):
        parser.add_argument("--start-ledger", type=int, default=None)
        parser.add_argument("--limit", type=int, default=200)
        parser.add_argument("--reset", action="store_true", help="Wipe projections and resync from scratch.")

    def handle(self, *args, **options):
        try:
            if options["reset"]:
                reset_projection()
            summary = sync_projection(
                start_ledger=options["start_ledger"], page_limit=options["limit"]
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(summary, indent=2, sort_keys=True))
