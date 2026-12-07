from getpass import getpass

from django.core.management.base import BaseCommand

from apps.hr.models import PunchMachineConfig


class Command(BaseCommand):
    help = 'Save the eTimeOffice account the ERP syncs from (asks for the password; it is not kept in the code).'

    def add_arguments(self, parser):
        parser.add_argument('corporate_id')
        parser.add_argument('username')
        parser.add_argument('--password')

    def handle(self, *args, **options):
        password = options['password'] or getpass('eTimeOffice password: ')
        config, _ = PunchMachineConfig.objects.update_or_create(
            corporate_id=options['corporate_id'],
            defaults={'username': options['username'], 'password': password, 'is_active': True, 'last_sync_time': None},
        )
        PunchMachineConfig.objects.exclude(pk=config.pk).update(is_active=False)
        self.stdout.write(self.style.SUCCESS(f'Punch machine saved: {config.corporate_id} ({config.id})'))
