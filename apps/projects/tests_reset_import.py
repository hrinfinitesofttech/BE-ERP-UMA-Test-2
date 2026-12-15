import json
import os
import tempfile
import uuid

from django.core.management import call_command
from django.db import models
from rest_framework.test import APITestCase

from apps.authentication.models import User
from apps.core.models import NumberingSetting
from apps.crm.models import Customer, CustomerPO
from apps.designer.models import DesignFile, DesignJob
from apps.purchase.models import PurchaseOrder, Supplier
from apps.store.models import ItemMaster, StockBalance

from .models import MasterTask, ProjectJobMaster, ProjectPlanningRecordStore


def make(model, **values):
    """A row with every required field filled in (enough for these tests)."""
    for f in model._meta.concrete_fields:
        if f.name in values or f.primary_key and not isinstance(f, models.CharField) or f.has_default() or f.null:
            continue
        if getattr(f, 'auto_now', False) or getattr(f, 'auto_now_add', False):
            continue
        if isinstance(f, (models.CharField, models.TextField)):
            values[f.name] = uuid.uuid4().hex[:8] if f.primary_key or f.unique else 'x'
        elif isinstance(f, (models.IntegerField, models.FloatField, models.DecimalField)):
            values[f.name] = 0
        elif isinstance(f, models.DateField):
            values[f.name] = '2026-01-01'
    return model.objects.create(**values)


ROWS = [
    {'row': 1, 'project_number': 'UTF-2149', 'job_number': 'UTF-2149', 'product_name': 'Rotary drum', 'material': '',
     'quantity': 1, 'unit': 'Nos', 'customer_name': 'Orbit Wires India Limited', 'start_date': '2021-04-13',
     'dispatch_date': '2021-06-23', 'year': 2021, 'checks': {}, 'parts': ['Heat exchanger 2 lac kcal']},
    {'row': 2, 'project_number': 'UTF-26-199', 'job_number': 'UTF -26-199', 'product_name': 'MS roller stand',
     'material': 'M.S', 'quantity': 1, 'unit': 'Nos', 'customer_name': 'Colourflex', 'start_date': '2026-12-15',
     'dispatch_date': '', 'year': 2026, 'checks': {}, 'parts': []},
]


class ResetAndImportTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create(id='U1', username='admin1', role_type='admin')
        self.client.force_authenticate(self.user)
        self.customer = make(Customer, company_name='orbit Wire India Limited')
        make(ProjectJobMaster, id='UTF-26-001', project_number='UTF-26-001', customer_name='Old', product_name='Old')
        ProjectPlanningRecordStore.objects.create(id='PLAN-OLD', project_id='UTF-26-001', data={'createdAt': '2026-12-01T10:00:00Z'})
        make(DesignJob, id='DJ1', design_job_number='DES-1', project_id='UTF-26-001', customer_name='Old', product_name='Old')
        self.po_file = make(DesignFile, name='po.pdf', data=b'x')
        make(DesignFile, name='drawing.dxf', data=b'y')
        make(CustomerPO, attachment_url=f'/api/design-files/{self.po_file.id}/download/?key=k')
        make(PurchaseOrder)
        make(Supplier)
        make(MasterTask)
        make(ItemMaster)
        make(StockBalance, quantity=40, available_quantity=40, total_value=4000)
        self.setting = make(NumberingSetting, doc_type='project', prefix='UTF-{YY}-', current_number=810, digit_count=3)
        self.path = os.path.join(tempfile.mkdtemp(), 'projects.json')
        json.dump(ROWS, open(self.path, 'w', encoding='utf-8'))

    def test_dry_run_changes_nothing(self):
        call_command('reset_and_import_projects', self.path, stdout=open(os.devnull, 'w'))
        self.assertTrue(ProjectJobMaster.objects.filter(id='UTF-26-001').exists())
        self.assertEqual(PurchaseOrder.objects.count(), 1)

    def test_apply_clears_transactions_keeps_masters_and_imports(self):
        call_command('reset_and_import_projects', self.path, apply=True, stdout=open(os.devnull, 'w'))
        # transactions are gone (also from the deleted-records bin)
        self.assertFalse(ProjectJobMaster._base_manager.filter(id='UTF-26-001').exists())
        self.assertFalse(ProjectPlanningRecordStore._base_manager.exists())
        self.assertFalse(DesignJob._base_manager.exists())
        self.assertFalse(PurchaseOrder._base_manager.exists())
        # masters stay, stock is 0, the customer PO file stays
        self.assertEqual((Supplier.objects.count(), MasterTask.objects.count(), ItemMaster.objects.count()), (1, 1, 1))
        self.assertEqual(StockBalance.objects.get().quantity, 0)
        self.assertEqual(list(DesignFile.objects.values_list('id', flat=True)), [self.po_file.id])
        # the sheet's projects
        old = ProjectJobMaster.objects.get(id='UTF-2149')
        self.assertEqual((old.customer_id, old.current_status, old.progress_percent), (self.customer.id, 'completed', 100))
        self.assertIn('Heat exchanger', old.specification)
        new = ProjectJobMaster.objects.get(id='UTF-26-199')
        self.assertEqual((new.customer_id, new.customer_name, new.current_status, new.job_number),
                         ('', 'Colourflex', 'production', 'UTF -26-199'))
        self.assertLess(old.created_at, new.created_at)
        # numbering continues after the highest number of the sheet
        self.setting.refresh_from_db()
        self.assertEqual(self.setting.current_number, 199)
        # browsers learn about the reset, and an old plan cannot come back
        self.assertTrue(self.client.get('/api/data-reset/').json()['resetAt'])
        res = self.client.put('/api/planning-records/PLAN-OLD/', {'id': 'PLAN-OLD', 'projectId': 'UTF-26-001',
                                                                  'createdAt': '2026-12-01T10:00:00Z'}, format='json')
        self.assertEqual(res.status_code, 409)
        res = self.client.put('/api/planning-records/PLAN-NEW/', {'id': 'PLAN-NEW', 'projectId': 'UTF-26-199',
                                                                  'createdAt': '2099-01-01T00:00:00Z'}, format='json')
        self.assertEqual(res.status_code, 201)

    def test_new_project_after_import_gets_the_next_number(self):
        call_command('reset_and_import_projects', self.path, apply=True, stdout=open(os.devnull, 'w'))
        res = self.client.post('/api/projects/', {'customerName': 'Colourflex', 'productName': 'Tank', 'customerId': 'C1'}, format='json')
        self.assertIn(res.status_code, (200, 201), res.content)
        self.assertEqual(res.json().get('projectNumber'), 'UTF-26-200')
