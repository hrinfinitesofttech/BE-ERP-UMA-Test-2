"""Nesting & Cutting: the two workflows end to end, and the rules that must never be broken."""
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounting.models import SalesInvoice
from apps.authentication.models import User
from apps.store.models import ItemMaster
from apps.store import stock

BASE = '/api/nesting/cutting'


class CuttingTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create(id='ADM', username='pankaj', role_type='admin', first_name='Pankaj')
        self.staff = User.objects.create(id='NST', username='nest', role_type='employee', first_name='Nest')
        self.admin, self.nesting = APIClient(), APIClient()
        self.admin.force_authenticate(self.boss)
        self.nesting.force_authenticate(self.staff)

    def call(self, client, path, data=None, method='post', status=None):
        response = getattr(client, method)(f'{BASE}/{path}', data, format=None if method == 'get' else 'json')
        if status:
            self.assertEqual(response.status_code, status, response.content)
        else:
            self.assertLess(response.status_code, 300, response.content)
        return response.json()

    def make_job(self, **extra):
        data = {'jobType': 'internal', 'projectNumber': 'PRJ-1', 'projectName': 'Tank',
                'parts': [{'partName': 'Flange', 'thicknessMm': 3, 'lengthMm': 200, 'widthMm': 200, 'requiredQty': 100, 'rate': 10}]}
        data.update(extra)
        return self.call(self.nesting, 'jobs/', data)

    def act(self, job, action, data=None, client=None, status=None):
        return self.call(client or self.nesting, f"jobs/{job['id']}/{action}/", data or {}, status=status)

    def sheet(self, **extra):
        data = {'materialType': 'MS', 'thicknessMm': 3, 'lengthMm': 2500, 'widthMm': 1250, 'quantity': 5}
        data.update(extra)
        return self.call(self.nesting, 'sheets/', data)

    def test_internal_job_from_request_to_close(self):
        job = self.make_job()
        sheet = self.sheet(unitWeightKg=100)
        # nothing moves without approval
        self.act(job, 'issue', {'sheetId': sheet['id'], 'quantity': 1}, status=400)
        self.act(job, 'start', {'machine': 'Laser'}, status=400)
        self.act(job, 'submit')
        self.act(job, 'approve', status=403)                         # not the admin
        job = self.act(job, 'approve', {'remarks': 'ok'}, client=self.admin)
        self.assertEqual(job['status'], 'approved')
        self.assertTrue(job['orderNumber'])
        self.act(job, 'start', {'machine': 'Laser'}, status=400)     # no material yet
        self.act(job, 'issue', {'sheetId': sheet['id'], 'quantity': 6}, status=400)   # no negative stock
        job = self.act(job, 'issue', {'sheetId': sheet['id'], 'quantity': 1})
        job = self.act(job, 'start', {'machine': 'Laser'})
        part = job['parts'][0]['id']
        job = self.act(job, 'entry', {'partId': part, 'goodQty': 30})
        job = self.act(job, 'entry', {'partId': part, 'goodQty': 40, 'rejectedQty': 2})
        self.assertEqual((job['goodQty'], job['pendingQty'], job['rejectedQty']), (70, 30, 2))
        self.act(job, 'entry', {'partId': part, 'goodQty': 31}, status=400)           # more than approved
        # partial hand-over while cutting is still running
        job = self.act(job, 'dispatch', {'lines': [{'partId': part, 'qty': 50}]})
        self.act(job, 'dispatch', {'lines': [{'partId': part, 'qty': 21}]}, status=400)
        handover = job['dispatches'][0]
        self.call(self.nesting, f"dispatches/{handover['id']}/receive/", {'lines': [{'partId': part, 'received': 48}]})
        job = self.act(job, 'entry', {'partId': part, 'goodQty': 30})
        self.assertEqual((job['status'], job['readyQty'], job['receivedQty']), ('cut', 52, 48))
        self.act(job, 'close', status=400)                           # material not reconciled
        self.call(self.nesting, f"issues/{job['issues'][0]['id']}/return/", {'scrapKg': 5, 'final': True})
        job = self.act(job, 'dispatch', {'lines': [{'partId': part, 'qty': 52}]})
        waiting = next(d for d in job['dispatches'] if d['status'] == 'sent')
        self.call(self.nesting, f"dispatches/{waiting['id']}/receive/", {})
        self.assertEqual(self.act(job, 'close')['status'], 'closed')

    def test_material_reconciliation_and_remnant(self):
        job = self.make_job()
        sheet = self.sheet(unitWeightKg=100, quantity=2)
        self.act(job, 'submit')
        self.act(job, 'approve', client=self.admin)
        job = self.act(job, 'issue', {'sheetId': sheet['id'], 'quantity': 1})
        issue = job['issues'][0]
        self.call(self.nesting, f"issues/{issue['id']}/return/", {'scrapKg': 101.5}, status=400)
        done = self.call(self.nesting, f"issues/{issue['id']}/return/", {
            'remnants': [{'lengthMm': 1000, 'widthMm': 1250, 'weightKg': 30}], 'scrapKg': 5, 'final': True})
        self.assertEqual((done['cuttingKg'], done['netConsumptionKg'], done['returnedKg'], done['scrapKg']), (65, 70, 30, 5))
        store = self.call(self.nesting, 'sheets/', method='get')
        remnant = next(s for s in store if s['kind'] == 'remnant')
        self.assertEqual((remnant['parentNo'], remnant['totalWeightKg']), (sheet['sheetNo'], 30))
        self.assertEqual(next(s for s in store if s['id'] == sheet['id'])['quantity'], 1)
        self.call(self.nesting, f"issues/{issue['id']}/return/", {'scrapKg': 1}, status=400)

    def test_weight_is_calculated_from_size(self):
        self.assertEqual(self.sheet()['unitWeightKg'], 73.594)
        self.assertEqual(self.sheet(materialType='Aluminium')['unitWeightKg'], 25.312)

    def test_change_after_approval_needs_approval_again(self):
        job = self.make_job()
        self.act(job, 'submit')
        job = self.act(job, 'approve', client=self.admin)
        sheet = self.sheet()
        part = job['parts'][0]
        same = self.call(self.nesting, f"jobs/{job['id']}/", {'remarks': 'urgent', 'parts': [part]}, method='patch')
        self.assertEqual(same['status'], 'approved')
        changed = self.call(self.nesting, f"jobs/{job['id']}/", {'parts': [{**part, 'requiredQty': 150}]}, method='patch')
        self.assertEqual(changed['status'], 'pending')
        self.act(changed, 'issue', {'sheetId': sheet['id'], 'quantity': 1}, status=400)
        self.assertIn('changed', [entry['action'] for entry in changed['logs']])

    def test_one_job_on_a_machine_at_a_time(self):
        sheet = self.sheet()
        jobs = []
        for _ in range(2):
            job = self.make_job()
            self.act(job, 'submit')
            self.act(job, 'approve', client=self.admin)
            self.act(job, 'issue', {'sheetId': sheet['id'], 'quantity': 1})
            jobs.append(job)
        self.act(jobs[0], 'start', {'machine': 'Laser'})
        self.act(jobs[1], 'start', {'machine': 'laser'}, status=400)
        self.act(jobs[0], 'hold')
        self.act(jobs[1], 'start', {'machine': 'Laser'})

    def test_configured_approver(self):
        job = self.make_job()
        self.act(job, 'submit')
        self.call(self.nesting, 'settings/', {'approverIds': ['NST']}, status=403)
        self.call(self.admin, 'settings/', {'approverIds': ['NST']})
        self.assertEqual(self.act(job, 'approve')['status'], 'approved')

    def test_external_job_with_customer_material_and_billing(self):
        job = self.make_job(jobType='external', companyName='Shah Engineering', materialOwnership='customer', gstPercent=18)
        company_sheet = self.sheet()
        self.act(job, 'submit')
        self.act(job, 'approve', client=self.admin)
        self.act(job, 'issue', {'sheetId': company_sheet['id'], 'quantity': 1}, status=400)
        job = self.act(job, 'material-in', {'materialType': 'MS', 'thicknessMm': 3, 'lengthMm': 2500, 'widthMm': 1250, 'quantity': 2})
        own = job['customerSheets'][0]
        # the customer's sheet cannot be used for a company job
        other = self.make_job()
        self.act(other, 'submit')
        self.act(other, 'approve', client=self.admin)
        self.act(other, 'issue', {'sheetId': own['id'], 'quantity': 1}, status=400)
        job = self.act(job, 'issue', {'sheetId': own['id'], 'quantity': 1})
        self.act(job, 'start', {'machine': 'Plasma'})
        job = self.act(job, 'entry', {'partId': job['parts'][0]['id'], 'goodQty': 100})
        self.call(self.nesting, f"issues/{job['issues'][0]['id']}/return/", {'scrapKg': 4, 'final': True})
        part = job['parts'][0]['id']
        self.act(job, 'dispatch', {'lines': [{'partId': part, 'qty': 60}]})
        self.act(job, 'dispatch', {'lines': [{'partId': part, 'qty': 40}], 'materialReturned': [{'sheetId': own['id'], 'qty': 1}]})
        self.act(job, 'close', status=400)                           # not billed
        job = self.act(job, 'bill')
        invoice = SalesInvoice.objects.get()
        self.assertEqual((float(invoice.taxable_amount), float(invoice.grand_total), float(invoice.cgst_amount)), (1000, 1180, 90))
        self.act(job, 'bill', status=400)                            # never billed twice
        job = self.act(job, 'close')
        self.assertEqual(job['status'], 'closed')
        report = self.call(self.admin, 'summary/', method='get')
        self.assertEqual(report['customers'][0]['billed'], 1180)
        self.assertEqual(report['externalJobs'], 1)

    def test_transfer_from_main_store_takes_stock(self):
        item = ItemMaster.objects.create(id='ITM-1', item_code='MS3', item_name='MS Sheet 3mm', category='Raw Material', uom='Kg')
        stock.move('MS3', 500, 'Opening', 'OP-1', item=item)
        self.sheet(itemCode='MS3', storeQty=368, quantity=5)
        self.assertEqual(stock.total_for('MS3'), 132)
        self.call(self.nesting, 'sheets/', {'materialType': 'MS', 'thicknessMm': 3, 'lengthMm': 2500, 'widthMm': 1250,
                                           'quantity': 5, 'itemCode': 'MS3', 'storeQty': 200}, status=400)
        self.assertEqual(len(self.call(self.nesting, 'sheets/', method='get')), 1)    # the refused one is not saved

    def test_material_request_is_closed_when_the_sheets_arrive(self):
        job = self.make_job()
        ask = {'materialType': 'MS', 'thicknessMm': 3, 'quantity': 2}
        self.act(job, 'material-request', ask, status=400)          # not approved yet
        self.act(job, 'submit')
        self.act(job, 'approve', client=self.admin)
        self.act(job, 'material-request', ask)
        wanted = self.call(self.nesting, 'material-requests/', method='get')[0]
        sheet = self.sheet(requestId=wanted['id'], quantity=2)
        done = self.call(self.nesting, 'material-requests/', method='get')[0]
        self.assertEqual((done['status'], done['sheetNo']), ('done', sheet['sheetNo']))
        self.call(self.nesting, 'sheets/', {'requestId': wanted['id'], 'thicknessMm': 3, 'quantity': 1, 'unitWeightKg': 5}, status=400)

