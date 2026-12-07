from datetime import datetime, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.hr import punch_sync


def _date(value):
    return datetime.strptime(value, '%Y-%m-%d').date()


class Command(BaseCommand):
    help = 'Pull punches from the punch machine. Without options: everything new since the last sync. Schedule it every few minutes.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, help='Re-read this many days, today included.')
        parser.add_argument('--from', dest='start', type=_date, help='yyyy-mm-dd')
        parser.add_argument('--to', dest='end', type=_date, help='yyyy-mm-dd (default today)')
        parser.add_argument('--clean', action='store_true', help='Also remove machine rows in the period that the machine does not have.')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        config = punch_sync.active_config()
        if not config:
            raise CommandError('No active punch machine configuration.')
        start = options['start']
        if not start and options['days']:
            start = timezone.localdate() - timedelta(days=max(0, options['days'] - 1))
        if options['clean'] and not start:
            raise CommandError('--clean needs --from or --days.')
        res = punch_sync.sync(config, start, options['end'], dry_run=options['dry_run'], clean=options['clean'],
                              mode='date_range' if start else 'incremental')
        if not res['success']:
            raise CommandError(res['error'])
        self.stdout.write(self.style.SUCCESS(res['message']))
