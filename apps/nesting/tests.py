from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User

from .models import NestingSheet, NestingWork


class NestingFlowTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create(id='ADM', username='boss', role_type='admin')
        self.worker = User.objects.create(id='W1', username='worker', role_type='employee')

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_request_accept_cut_return_done(self):
        worker, boss = self.as_user(self.worker), self.as_user(self.boss)
        sheet = worker.post('/api/nesting/sheets/', {'material': 'SS 304', 'thicknessMm': 3, 'lengthMm': 2500,
                                                     'widthMm': 1250, 'quantity': 5}, format='json').json()
        work = worker.post('/api/nesting/works/', {'projectType': 'internal', 'projectName': 'PRJ-1', 'taskName': 'Flange',
                                                   'quantity': 10}, format='json')
        self.assertEqual(work.status_code, 201, work.content)
        url = f"/api/nesting/works/{work.json()['id']}"
        take = {'sheetId': sheet['id'], 'quantity': 2}
        self.assertEqual(worker.post(f'{url}/take/', take, format='json').status_code, 400)       # not accepted yet
        self.assertEqual(worker.post(f'{url}/accept/').status_code, 403)
        self.assertEqual(boss.post(f'{url}/accept/').status_code, 200)
        self.assertEqual(worker.post(f'{url}/take/', {**take, 'quantity': 9}, format='json').status_code, 400)
        res = worker.post(f'{url}/take/', take, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        use = res.json()['uses'][0]
        back = worker.post(f"/api/nesting/uses/{use['id']}/return/",
                           {'quantity': 1, 'offcutLengthMm': 800, 'offcutWidthMm': 400, 'offcutQuantity': 1}, format='json')
        self.assertEqual(back.status_code, 200, back.content)
        self.assertEqual(NestingSheet.objects.get(pk=sheet['id']).quantity, 4)
        self.assertEqual(NestingSheet.objects.get(is_offcut=True).quantity, 1)
        self.assertEqual(worker.post(f'{url}/done/', {'quantity': 4}, format='json').json()['status'], 'cutting')
        self.assertEqual(worker.post(f'{url}/done/', {'quantity': 7}, format='json').status_code, 400)
        self.assertEqual(worker.post(f'{url}/done/', {'quantity': 6}, format='json').json()['status'], 'done')
        self.assertEqual(NestingWork.objects.get().done_qty, 10)
