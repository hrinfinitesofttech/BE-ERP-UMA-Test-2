from datetime import date

from django.core.management.base import BaseCommand

from apps.hr.models import PunchMachineConfig
from apps.hr.views import PunchMachineSyncView


class Command(BaseCommand):
    help = "Pull today's punches (and optionally earlier days) from the punch machine. Schedule it every few minutes."

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=1, help='How many days back to pull, today included (default 1).')

    def handle(self, *args, **options):
        config = PunchMachineConfig.objects.filter(is_active=True).first()
        if not config:
            self.stdout.write(self.style.ERROR('No active punch machine configuration.'))
            return
        from datetime import timedelta
        today = date.today()
        start = today - timedelta(days=max(0, options['days'] - 1))
        res = PunchMachineSyncView()._sync_date_range(config, start.strftime('%d/%m/%Y'), today.strftime('%d/%m/%Y'), allow_simulation=False)
        style = self.style.SUCCESS if res.get('success') else self.style.ERROR
        self.stdout.write(style(str(res.get('message') or res.get('error') or res)))
