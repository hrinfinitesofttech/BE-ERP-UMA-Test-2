from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.designer.models import DesignJob

from .models import NestingSheet, NestingWork


def design(key, **extra):
    return DesignJob.objects.create(
        id=key, design_job_number=key, project_id=f'P-{key}', project_number=f'PRJ-{key}', customer_id='C1',
        customer_name='Customer', product_name='Tank', delivery_date='2026-12-31', created_date='2026-12-11', **extra)


class NestingFlowTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create(id='ADM', username='boss', role_type='admin')
        self.worker = User.objects.create(id='W1', username='worker', role_type='employee')
        design('D1', attachments=[{'name': 'tank.dxf', 'url': '/api/design-files/x/download/', 'size': '1 KB'}])
        design('D2')   # nothing uploaded yet

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_only_uploaded_designs_can_be_cut(self):
        worker = self.as_user(self.worker)
        self.assertEqual([d['id'] for d in worker.get('/api/nesting/designs/').json()['items']], ['D1'])
        res = worker.post('/api/nesting/works/', {'designJobId': 'D2', 'taskName': 'Side', 'quantity': 1}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_nest_approve_cut_return(self):
        worker, boss = self.as_user(self.worker), self.as_user(self.boss)
        sheet = worker.post('/api/nesting/sheets/', {'material': 'SS 304', 'thicknessMm': 3, 'lengthMm': 2500,
                                                     'widthMm': 1250, 'quantity': 5}, format='json').json()
        work = worker.post('/api/nesting/works/', {'designJobId': 'D1', 'taskName': 'Side', 'quantity': 10}, format='json')
        self.assertEqual(work.status_code, 201, work.content)
        self.assertEqual(work.json()['status'], 'planning')
        url = f"/api/nesting/works/{work.json()['id']}"
        take = {'sheetId': sheet['id'], 'quantity': 2}
        post = lambda who, action, body=None: who.post(f'{url}/{action}/', body or {}, format='json')

        self.assertEqual(post(worker, 'submit').status_code, 400)                    # no plate yet
        self.assertEqual(post(boss, 'accept').status_code, 400)                      # nothing sent for approval
        res = post(worker, 'take', take)
        use = res.json()['uses'][0]
        self.assertEqual(post(worker, 'done', {'quantity': 1}).status_code, 400)     # not approved
        self.assertEqual(post(worker, 'cancel').status_code, 400)                    # plates are out
        self.assertEqual(post(worker, 'submit').json()['status'], 'requested')
        back = f"/api/nesting/uses/{use['id']}/return/"
        self.assertEqual(worker.post(back, {'quantity': 1}, format='json').status_code, 400)   # waiting
        self.assertEqual(post(worker, 'accept').status_code, 403)
        self.assertEqual(post(boss, 'accept').status_code, 200)
        self.assertEqual(post(worker, 'take', take).status_code, 400)                # needs "change plate"
        self.assertEqual(post(worker, 'change').json()['status'], 'planning')
        self.assertEqual(post(worker, 'done', {'quantity': 1}).status_code, 400)     # approval was withdrawn
        post(worker, 'submit')
        post(boss, 'accept')

        res = worker.post(back, {'quantity': 1, 'offcutLengthMm': 800, 'offcutWidthMm': 400, 'offcutQuantity': 1},
                          format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(NestingSheet.objects.get(pk=sheet['id']).quantity, 4)
        self.assertEqual(NestingSheet.objects.get(is_offcut=True).quantity, 1)
        self.assertEqual(post(worker, 'done', {'quantity': 4}).json()['status'], 'cutting')
        self.assertEqual(post(worker, 'done', {'quantity': 7}).status_code, 400)
        self.assertEqual(post(worker, 'done', {'quantity': 6}).json()['status'], 'done')
        self.assertEqual(NestingWork.objects.get().done_qty, 10)

    def test_rejected_work_is_changed_and_sent_again(self):
        worker, boss = self.as_user(self.worker), self.as_user(self.boss)
        sheet = worker.post('/api/nesting/sheets/', {'material': 'MS', 'thicknessMm': 5, 'quantity': 3}, format='json').json()
        work = worker.post('/api/nesting/works/', {'designJobId': 'D1', 'taskName': 'Base', 'quantity': 1}, format='json').json()
        url = f"/api/nesting/works/{work['id']}"
        post = lambda who, action, body=None: who.post(f'{url}/{action}/', body or {}, format='json')
        post(worker, 'take', {'sheetId': sheet['id'], 'quantity': 1})
        post(worker, 'submit')
        self.assertEqual(post(boss, 'reject').status_code, 400)                      # a reason is needed
        self.assertEqual(post(boss, 'reject', {'reason': 'Use 6 mm'}).json()['status'], 'rejected')
        self.assertEqual(post(worker, 'done', {'quantity': 1}).status_code, 400)
        self.assertEqual(post(worker, 'take', {'sheetId': sheet['id'], 'quantity': 1}).status_code, 200)
        again = post(worker, 'submit').json()
        self.assertEqual((again['status'], again['reject_reason']), ('requested', ''))
