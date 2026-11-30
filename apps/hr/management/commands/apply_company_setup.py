"""
Apply the company's rules (rules and regulation.pdf) to the ERP. Safe to run again: it only sets what the rules say.

    python manage.py apply_company_setup

* Weekly off = Thursday (payroll and attendance read it from PayrollSettings.weekly_off_day)
* Worker shift 8:30 AM - 8:00 PM and Staff shift 9:00 AM - 8:00 PM, both with Thursday off
* Company contact numbers, websites and logo for the letters, payslips and PDFs
"""
from django.core.management.base import BaseCommand

from apps.hr import company_policy as policy
from apps.hr.models import PayrollSettings, ShiftMaster


class Command(BaseCommand):
    help = 'Apply the company rules and regulations (weekly off, shifts, contact details) to the ERP.'

    def handle(self, *args, **options):
        s = PayrollSettings.load()
        s.weekly_off_day = policy.WEEKLY_OFF_WEEKDAY
        s.save()
        self.stdout.write(f'weekly off day -> {policy.WEEKLY_OFF}')

        for sid, spec in (('SHF-WORKER', policy.WORKER_SHIFT), ('SHF-STAFF', policy.STAFF_SHIFT)):
            label = f"{spec['name']} ({spec['start']} - {spec['end']})"
            obj, created = ShiftMaster.all_objects.update_or_create(id=sid, defaults={
                'shift_name': label, 'start_time': spec['start'], 'end_time': spec['end'], 'weekly_off': policy.WEEKLY_OFF,
                'status': 'Active', 'is_active': True, 'deleted_at': None, 'deleted_by': '',
                'late_rule': 'Employees must report to work on time.',
                'overtime_rule': 'Overtime must be approved by the authorized person.',
            })
            self.stdout.write(f"shift {'created' if created else 'updated'}: {label}")
        updated = ShiftMaster.objects.exclude(weekly_off=policy.WEEKLY_OFF).update(weekly_off=policy.WEEKLY_OFF)
        if updated:
            self.stdout.write(f'{updated} other shift(s): weekly off -> {policy.WEEKLY_OFF}')

        try:
            from apps.core.models import CompanySetting
            c = CompanySetting.objects.first() or CompanySetting.objects.create()
            c.phone = policy.CONTACT_NUMBERS
            c.website = ' | '.join(policy.WEBSITES)
            c.logo_url = '/uma-logo.png'
            c.save()
            self.stdout.write('company contact numbers, websites and logo updated')
        except Exception as e:  # never block the rest of the setup
            self.stdout.write(self.style.WARNING(f'company profile not updated: {e}'))
        self.stdout.write(self.style.SUCCESS('Company setup applied.'))
