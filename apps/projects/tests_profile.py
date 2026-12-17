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


class OldProjectProfileTests(TestCase):
    """
    A project imported from the job list: its job is written "UTF -25-98" in some modules and "UTF-25-098" in
    others. Everything done on it anywhere in the ERP shows on the project page.
    """

    def setUp(self):
        from datetime import date

        from apps.accounting.finance_models import JobCostEntry, JobCostStatus
        from apps.core.models import Notification
        from apps.designer.models import BOMHeader
        from apps.production.models import ProductionMaterialRequest
        from apps.projects.models import ProjectPlanningRecordStore
        from apps.purchase.models import PurchaseRequisition, RequestForQuotation
        from apps.store.models import MaterialIssue, MaterialReturn

        ProjectJobMaster.objects.create(
            id='UTF-25-098', project_number='UTF-25-098', job_number='UTF -25-98', customer_id='C9', customer_name='GOPAL SANCKS',
            product_name='30MTR CHIMNEY', quantity=1, start_date='2025-07-08',
            linked_records={'source': 'Job Number List 2021-2026', 'sheetRow': 938, 'sheetJobNo': 'UTF -25-98'})
        ProjectPlanningRecordStore.objects.create(id='PLN-2026-0022', planning_number='PLN-2026-0022', project_id='UTF-25-098', data={
            'id': 'PLN-2026-0022', 'projectId': 'UTF-25-098', 'tasks': [
                {'taskName': 'Shell rolling', 'department': 'Production', 'assignedPersons': ['Ramesh'], 'status': 'completed', 'progressPercent': 100},
                {'taskName': 'Welding', 'department': 'Production', 'status': 'in_progress', 'progressPercent': 50},
                {'taskName': 'Painting', 'department': 'Production', 'status': 'pending', 'progressPercent': 0}]})
        BOMHeader.objects.create(id='BOM-UTF -25-98', bom_number='BOM-UTF -25-98', design_job_id='UTF -25-98', status='draft')
        PurchaseRequisition.objects.create(id='PR-1', pr_number='PR-1', project_id='UTF-25-098', job_code='UTF -25-98',
                                           requested_by='Store', request_date='2026-12-01', required_by_date='2026-12-10', status='Submitted')
        RequestForQuotation.objects.create(id='RFQ-1', rfq_number='REQ-1', project_id='UTF-25-098', subject='MS PIPE', status='Sent to Suppliers')
        MaterialIssue.objects.create(id='UTF -25-98', issue_number='UTF -25-98', project_id='UTF-25-098', issued_to='Production',
                                     issue_date='2026-12-02', status='Fully Issued')
        ProductionMaterialRequest.objects.create(id='UTF -25-98', request_number='UTF -25-98', project_id='UTF-25-098', status='Fully Issued')
        MaterialReturn.objects.create(id='WO-UTF -25-98-A', return_number='WO-UTF -25-98-A', project_id='UTF-25-098',
                                      returned_by='Production', return_date='2026-12-05')
        JobCostEntry.objects.create(entry_no='JC-1', entry_date=date(2026, 12, 2), job_number='UTF -25-98', kind='material',
                                    description='Material issued UTF -25-98', amount=12500, source_ref='UTF -25-98')
        JobCostStatus.objects.update_or_create(job_number='UTF -25-98', defaults={'status': 'WIP'})
        Notification.objects.create(title='Material Dispatched: UTF -25-98', message='Issued raw materials for Job UTF -25-98.')
        Notification.objects.create(title='Parts', message='MIHIR uploaded 10 part drawing(s) for UTF-25-098 · 30MTR CHIMNEY')
        Notification.objects.create(title='Other', message='Nothing about this job: UTF-25-0980 is another one.')
        self.admin = User.objects.create(id='ADM', username='boss', role_type='admin')

    def test_everything_done_on_the_project_is_found(self):
        api = APIClient()
        api.force_authenticate(self.admin)
        res = api.get('/api/projects/UTF-25-098/profile/')
        self.assertEqual(res.status_code, 200, res.content)
        p = res.json()
        dept = {d['key']: d for d in p['departments']}
        # the plan of the Project Planning screen counts
        self.assertEqual(len(p['planning']['stages']), 3)
        self.assertEqual(p['planning']['number'], 'PLN-2026-0022')
        self.assertEqual(dept['planning']['percent'], 33)
        # no work order yet: production shows the plan's production tasks (100 + 50 + 0) / 3
        self.assertEqual(dept['production']['percent'], 50)
        self.assertEqual(dept['production']['note'], '1 of 3 tasks complete in the project plan')
        # store: the issue slip, the production request with the same number counted once, and the return
        self.assertEqual([i['number'] for i in p['store']['issues']], ['UTF -25-98'])
        self.assertEqual(len(p['store']['returns']), 1)
        self.assertEqual(dept['store']['percent'], 100)
        self.assertEqual(len(p['purchase']['rfqs']), 1)
        self.assertEqual([b['number'] for b in p['design']['boms']], ['BOM-UTF -25-98'])
        self.assertEqual(p['accounts']['jobCost']['status'], 'WIP')
        self.assertEqual(p['accounts']['jobCost']['total'], 12500)
        self.assertEqual(p['sales']['imported']['row'], '938')
        notes = [h['note'] for h in p['history']]
        self.assertTrue(any('Issued raw materials' in n for n in notes))
        self.assertTrue(any('MIHIR uploaded' in n for n in notes))
        self.assertFalse(any('another one' in n for n in notes))
        steps = {j['key']: j['status'] for j in p['journey']}
        self.assertEqual((steps['planning'], steps['store'], steps['production']), ('active', 'done', 'active'))
        still = [x['name'] for x in p['pending']]
        self.assertNotIn('Project planning', still)
        self.assertNotIn('Material issue', still)
        self.assertNotIn('Work order', still)
