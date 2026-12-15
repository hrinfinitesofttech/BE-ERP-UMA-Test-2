from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.crm.models import CustomerPO, Quotation
from apps.designer.models import DesignJob
from apps.nesting.models import DesignPart
from apps.projects.models import ProjectJobMaster


class ProjectProfileTests(TestCase):
    def setUp(self):
        self.prj = ProjectJobMaster.objects.create(
            id='UTF-26-001', project_number='UTF-26-001', job_number='JOB-2026-0001', customer_id='C1',
            customer_name='Shital Industry', customer_po_number='PO-111-01', product_name='Tank', quantity=1,
            order_value=500000, start_date='2026-12-01', target_delivery_date='2027-01-31')
        Quotation.objects.create(id='Q1', quotation_number='QT-2026-0007', date='2026-11-20', customer_id='C1',
                                 customer_name='Shital Industry', grand_total=480000, status='accepted', current_revision=1,
                                 revisions=[{'revisionNumber': 0, 'grandTotal': 500000}, {'revisionNumber': 1, 'grandTotal': 480000}])
        CustomerPO.objects.create(id='CPO1', po_number='PO-111-01', customer_id='C1', customer_name='Shital Industry',
                                  quotation_number='QT-2026-0007', po_date='2026-11-28', po_value=480000)
        DesignJob.objects.create(id='DES-1', design_job_number='DES-1', project_id='UTF-26-001', customer_id='C1',
                                 customer_name='Shital Industry', product_name='Tank', delivery_date='2027-01-31',
                                 created_date='2026-12-02', status='in_progress')
        DesignPart.objects.create(design_job_id='DES-1', part_no='P-001', part_name='Shell', quantity=1, file_url='/api/x/')
        DesignPart.objects.create(design_job_id='DES-1', part_no='P-002', part_name='Dish end', quantity=2)
        self.admin = User.objects.create(id='ADM', username='boss', role_type='admin')
        self.staff = User.objects.create(id='W1', username='worker', role_type='employee')

    def get(self, user, ref='UTF-26-001'):
        api = APIClient()
        api.force_authenticate(user)
        return api.get(f'/api/projects/{ref}/profile/')

    def test_profile_brings_the_whole_project_together(self):
        res = self.get(self.admin)
        self.assertEqual(res.status_code, 200, res.content)
        p = res.json()
        self.assertEqual(p['sales']['quotations'][0]['number'], 'QT-2026-0007')
        self.assertEqual(len(p['sales']['quotations'][0]['revisions']), 2)
        self.assertEqual(p['sales']['customerPo']['number'], 'PO-111-01')
        self.assertEqual(p['design']['parts'], {'total': 2, 'drawingUploaded': 1, 'designPending': 1, 'cut': 0, 'cutting': 0})
        dept = {d['key']: d for d in p['departments']}
        self.assertEqual(dept['design']['percent'], 50)
        self.assertEqual(dept['sales']['done'], 2)   # quotation + PO, no sales order
        steps = {j['key']: j['status'] for j in p['journey']}
        self.assertEqual((steps['quotation'], steps['po'], steps['so'], steps['design']), ('done', 'done', 'pending', 'active'))
        still = [x['name'] for x in p['pending']]
        for name in ('Sales order', 'Customer PO copy', '1 part drawings', 'BOM', 'Invoice', 'Payment'):
            self.assertIn(name, still)
        self.assertNotIn('Quotation', still)
        self.assertEqual(p['project']['orderValue'], 500000)

    def test_amounts_are_hidden_from_others_and_project_found_by_number(self):
        p = self.get(self.staff, 'JOB-2026-0001').json()
        self.assertEqual(p['project']['orderValue'], 0)
        self.assertEqual(p['sales']['quotations'][0]['value'], 0)
        self.assertFalse(p['accounts']['amountsShown'])
        self.assertEqual(self.get(self.admin, 'NOPE').status_code, 404)
