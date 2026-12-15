"""
Start the shop-floor modules afresh and load the company's real project list.

    python manage.py reset_and_import_projects projects.json            # dry run: only counts
    python manage.py reset_and_import_projects projects.json --apply    # delete and import

1. Deletes every transaction of Projects, Designer, Nesting, Purchase, Store and Production (projects, plans,
   design jobs, BOMs, nesting works, PR / RFQ / PO, GRN / issues / returns, work orders, QC, packing, dispatch...).
   Master data stays: item master, categories, UOM, warehouses, suppliers, task and BOM templates, work centres,
   routing, workers and the nesting sheet store. Store stock is set to 0.
   Design files still linked from CRM (customer PO files) are kept.
2. Imports the projects of the JSON made from the Job Number List: each row becomes a project with its UTF no.,
   linked to the CRM customer whose name matches (otherwise only the name is kept).
3. The next new project continues after the highest UTF number of this year.
"""
import json
import re
from datetime import date, datetime, time

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone

MODULES = ['projects', 'designer', 'nesting', 'purchase', 'store', 'production']
KEEP = {
    'projects.mastertask', 'designer.bomtemplate', 'nesting.nestingsheet', 'purchase.supplier', 'purchase.suppliercontact',
    'store.itemcategory', 'store.uommaster', 'store.itemmaster', 'store.warehouse', 'store.warehouselocation',
    'store.stockbalance', 'store.itempacking', 'production.workcenter', 'production.routingoperation',
    'production.workermaster',
}
SOURCE = 'Job Number List 2021-2026'


def name_key(name):
    """'Haldiram Pvt. Ltd.', 'HALDIRAM PVT LTD' and 'Haldirams' are the same customer."""
    words = re.sub(r'[^A-Z0-9 ]', ' ', (name or '').upper()).split()
    drop = {'PVT', 'PRIVATE', 'LTD', 'LIMITED', 'LLP', 'CO', 'M', 'S', 'MS', 'THE', 'AND'}
    return ''.join(w[:-1] if len(w) > 3 and w.endswith('S') else w for w in words if w not in drop)   # Wire = Wires


def design_files_in_use():
    """Ids of design files that records outside the deleted modules still link to (e.g. customer PO files)."""
    used = set()
    for model in apps.get_app_config('crm').get_models():
        fields = [f.attname for f in model._meta.concrete_fields if f.get_internal_type() in ('CharField', 'TextField', 'JSONField')]
        for row in model._base_manager.values_list(*fields):
            for value in row:
                used.update(re.findall(r'/design-files/([\w-]+)/', json.dumps(value) if not isinstance(value, str) else value))
    return used


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('projects_json')
        parser.add_argument('--apply', action='store_true', help='really delete and import (otherwise a dry run)')

    def handle(self, projects_json, apply=False, **options):
        try:
            rows = json.load(open(projects_json, encoding='utf-8'))
        except (OSError, ValueError) as e:
            raise CommandError(f'Cannot read {projects_json}: {e}')
        numbers = [r['project_number'] for r in rows]
        if len(numbers) != len(set(numbers)):
            raise CommandError('The project numbers in the file are not unique.')

        doomed = [m for a in MODULES for m in apps.get_app_config(a).get_models() if m._meta.label_lower not in KEEP]
        self.stdout.write('Will delete:')
        for m in doomed:
            n = m._base_manager.count()
            if n:
                self.stdout.write(f'  {m._meta.label}: {n}')
        self.stdout.write(f'Will import {len(rows)} projects.')
        if not apply:
            self.stdout.write('Dry run only. Add --apply to do it.')
            return

        with transaction.atomic():
            self.delete(doomed)
            self.reset_stock()
            self.load(rows)
            self.numbering()
            # browsers clear their saved copies of the cleared data when they see this (see data_reset.py)
            from apps.core.models import DataImportLog
            from apps.projects.data_reset import RESET_KIND
            now = timezone.now()
            DataImportLog.objects.create(
                id=f'RESET-{now:%Y%m%d%H%M%S}', entity_type=RESET_KIND, file_name=SOURCE, records_count=len(rows),
                status='Completed', imported_by='reset_and_import_projects', imported_at=now.isoformat())
        self.stdout.write(self.style.SUCCESS('Done.'))

    def delete(self, doomed):
        keep_files = design_files_in_use()
        DesignFile = apps.get_model('designer', 'DesignFile')
        left = list(doomed)
        for _ in range(len(left) + 1):                       # protected links: delete the others first, then retry
            if not left:
                break
            waiting = []
            for m in left:
                qs = m._base_manager.all()
                if m is DesignFile:
                    qs = qs.exclude(pk__in=keep_files)
                try:
                    qs.delete()
                except ProtectedError:
                    waiting.append(m)
            left = waiting
        if left:
            raise CommandError(f'Could not delete: {", ".join(m._meta.label for m in left)}')
        self.stdout.write(f'Deleted. Design files kept for CRM: {len(keep_files)}')

    def reset_stock(self):
        StockBalance = apps.get_model('store', 'StockBalance')
        n = StockBalance._base_manager.update(quantity=0, reserved_quantity=0, available_quantity=0, total_value=0)
        self.stdout.write(f'Store stock set to 0 on {n} rows.')

    def load(self, rows):
        Project = apps.get_model('projects', 'ProjectJobMaster')
        Customer = apps.get_model('crm', 'Customer')
        customers = {}
        for c in Customer.objects.all().only('id', 'company_name'):
            customers.setdefault(name_key(c.company_name), c)
        linked = 0
        created = []
        for i, r in enumerate(rows):
            customer = customers.get(name_key(r.get('customer_name'))) if r.get('customer_name') else None
            linked += bool(customer)
            done = True                                     # the list holds past jobs: every one is finished
            spec = []
            if r.get('material'):
                spec.append(f"Material: {r['material']}")
            if r.get('parts'):
                spec.append('Includes: ' + '; '.join(r['parts']))
            created.append(Project(
                id=r['project_number'][:64], project_number=r['project_number'][:64], job_number=(r.get('job_number') or r['project_number'])[:64],
                customer_id=customer.id if customer else '', customer_name=(customer.company_name if customer else r.get('customer_name') or '')[:200],
                product_name=(r.get('product_name') or r['project_number'])[:200], specification='\n'.join(spec),
                quantity=int(r.get('quantity') or 1), unit=r.get('unit') or 'Nos', order_value=0,
                start_date=r.get('start_date') or '', target_delivery_date=r.get('dispatch_date') or '',
                actual_delivery_date=r.get('dispatch_date') or None,
                current_status='completed' if done else 'production', progress_percent=100 if done else 0,
                priority='medium', stage=('Dispatched' if r.get('dispatch_date') else 'Completed') if done else 'Production',
                health_status='on_track',
                linked_records={'source': SOURCE, 'sheetRow': r.get('row'), 'sheetJobNo': r.get('job_number'),
                                **({'checks': r['checks']} if r.get('checks') else {})},
            ))
        Project.objects.bulk_create(created, batch_size=200)
        # newest first in the lists: the created time follows the sheet's start date (row order breaks ties)
        for i, (p, r) in enumerate(zip(created, rows)):
            d = r.get('start_date') or f"{r.get('year') or 2021}-01-01"
            when = timezone.make_aware(datetime.combine(date.fromisoformat(d), time(0, 0))) + timezone.timedelta(seconds=i)
            Project._base_manager.filter(pk=p.pk).update(created_at=when)
        self.stdout.write(f'Imported {len(created)} projects; {linked} linked to a CRM customer.')

    def numbering(self):
        Project = apps.get_model('projects', 'ProjectJobMaster')
        Setting = apps.get_model('core', 'NumberingSetting')
        setting = Setting.objects.filter(doc_type='project').first()
        yy = date.today().year % 100
        used = [int(m.group(1)) for v in Project._base_manager.values_list('project_number', flat=True)
                for m in [re.match(rf'^UTF-{yy:02d}-(\d+)$', v or '')] if m]
        if setting:
            setting.current_number = max(used, default=0)
            setting.sample_preview = f'UTF-{yy:02d}-{setting.current_number:0{setting.digit_count or 3}d}'
            setting.save(update_fields=['current_number', 'sample_preview'])
        self.stdout.write(f'Next project number: UTF-{yy:02d}-{max(used, default=0) + 1:03d}')
