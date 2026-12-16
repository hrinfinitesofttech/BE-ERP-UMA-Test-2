from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.authentication.models import User

from .models import CuttingRun, NestingWork
from .tests import design


class PlateRunTests(TestCase):
    """Choose many parts for one plate -> approval by the approver -> Start (timer) -> End (pieces cut)."""

    def setUp(self):
        self.pankaj = User.objects.create(id='P1', username='pankaj', first_name='Pankaj', role_type='admin')
        self.other = User.objects.create(id='A2', username='otheradmin', role_type='admin')
        self.sahid = User.objects.create(id='S1', username='sahid', role_type='employee', approver_id='P1')
        self.api = {u.id: APIClient() for u in (self.pankaj, self.other, self.sahid)}
        for u in (self.pankaj, self.other, self.sahid):
            self.api[u.id].force_authenticate(u)
        design('D1')
        self.parts = self.api['P1'].post('/api/nesting/parts/', {'designJobId': 'D1', 'parts': [
            {'partName': f'Rib {n}', 'quantity': q, 'material': 'MS', 'thicknessMm': 5, 'fileUrl': f'/f{n}/'}
            for n, q in ((1, 2), (2, 4), (3, 1))]}, format='json').json()['items']
        self.sheet = self.api['P1'].post('/api/nesting/sheets/', {'material': 'MS', 'thicknessMm': 5, 'quantity': 5},
                                         format='json').json()

    def send(self, rows, user='S1', **extra):
        return self.api[user].post('/api/nesting/works/', {'designJobId': 'D1', 'sheetId': self.sheet['id'], 'sheets': 1,
                                                           'parts': rows, **extra}, format='json')

    def now(self):
        return {p['partNo']: p for p in self.api['S1'].get('/api/nesting/parts/').json()['items']}

    def act(self, work, action, user='S1', **body):
        return self.api[user].post(f'/api/nesting/works/{work}/{action}/', body, format='json')

    def test_parts_on_one_plate_go_for_approval_then_are_cut_with_the_timer(self):
        a, b, c = self.parts
        res = self.send([{'partId': a['id']}, {'partId': b['id'], 'quantity': 3}])
        self.assertEqual(res.status_code, 201, res.content)
        w = res.json()
        self.assertEqual((w['status'], w['quantity'], w['taskName']), ('requested', 5, '2 parts: P-001, P-002'))
        self.assertEqual([(l['partNo'], l['quantity']) for l in w['lines']], [('P-001', 2), ('P-002', 3)])
        self.assertEqual({k: p['status'] for k, p in self.now().items()}, {'P-001': 'waiting', 'P-002': 'waiting', 'P-003': 'ready'})
        # a part already in a work cannot be chosen again
        self.assertEqual(self.send([{'partId': a['id']}]).status_code, 400)
        # Sahid's approver is Pankaj: the other admin cannot decide, Pankaj can; Sahid sees who it goes to
        self.assertEqual(self.api['S1'].get('/api/nesting/works/').json()['myApprover'], 'Pankaj')
        self.assertEqual(self.act(w['id'], 'start').status_code, 400)                 # not approved yet
        self.assertEqual(self.act(w['id'], 'accept', 'A2').status_code, 403)
        # Pankaj approves only after ticking that the drawings and images were checked
        self.assertEqual(self.act(w['id'], 'accept', 'P1').status_code, 400)
        self.assertEqual(self.act(w['id'], 'accept', 'P1', checked=True).status_code, 200)
        self.assertEqual(self.now()['P-001']['status'], 'approved')

        self.assertEqual(self.act(w['id'], 'end').status_code, 400)                   # not started
        started = self.act(w['id'], 'start')
        self.assertEqual(started.status_code, 200, started.content)
        self.assertTrue(started.json()['runningSince'])
        self.assertEqual(self.now()['P-002']['status'], 'cutting')
        self.assertEqual(self.act(w['id'], 'start').status_code, 400)                 # already running
        run = CuttingRun.objects.get()
        run.started_at = timezone.now() - timedelta(minutes=42)
        run.save()
        # first plate: all of P-001, 1 of P-002
        lines = {l['partNo']: l['id'] for l in started.json()['lines']}
        bad = self.act(w['id'], 'end', parts=[{'lineId': lines['P-001'], 'quantity': 3}])
        self.assertEqual(bad.status_code, 400)                                        # only 2 to cut
        end = self.act(w['id'], 'end', parts=[{'lineId': lines['P-001'], 'quantity': 2}, {'lineId': lines['P-002'], 'quantity': 1}])
        self.assertEqual(end.status_code, 200, end.content)
        e = end.json()
        self.assertEqual((e['status'], e['doneQty'], e['runningSince']), ('cutting', 3, None))
        self.assertGreaterEqual(e['cutSeconds'], 42 * 60)
        self.assertEqual((e['runs'][0]['cutQty'], e['runs'][0]['plate']), (3, f"{self.sheet['sheetNo']} x 1"))
        p = self.now()
        self.assertEqual((p['P-001']['status'], p['P-002']['status'], p['P-002']['cutQty']), ('cut', 'approved', 1))
        # next plate: the rest; the work is done
        self.act(w['id'], 'start')
        done = self.act(w['id'], 'end', parts=[{'partId': b['id'], 'quantity': 2}])
        self.assertEqual(done.json()['status'], 'done')
        self.assertEqual(len(done.json()['runs']), 2)
        self.assertEqual(self.now()['P-002']['status'], 'partly_cut')               # 3 of 4: one more can be sent
        self.assertEqual(self.now()['P-002']['leftQty'], 1)

    def test_reject_puts_the_plate_back_and_frees_the_parts(self):
        a = self.parts[0]
        w = self.send([{'partId': a['id']}]).json()
        self.assertEqual(self.api['S1'].get('/api/nesting/sheets/').json()['items'][0]['quantity'], 4)
        self.assertEqual(self.act(w['id'], 'reject', 'P1').status_code, 400)          # reason needed
        self.assertEqual(self.act(w['id'], 'reject', 'P1', reason='Use 6 mm').status_code, 200)
        self.assertEqual(self.api['S1'].get('/api/nesting/sheets/').json()['items'][0]['quantity'], 5)
        p = self.now()['P-001']
        self.assertEqual((p['status'], p['rejectReason']), ('rejected', 'Use 6 mm'))
        self.assertEqual(self.send([{'partId': a['id']}]).status_code, 201)            # chosen again

    def test_checks_on_the_request(self):
        a = self.parts[0]
        self.assertEqual(self.send([]).status_code, 400)
        self.assertEqual(self.send([{'partId': a['id'], 'quantity': 3}]).status_code, 400)   # only 2 needed
        self.assertEqual(self.send([{'partId': 99999}]).status_code, 400)
        no_plate = self.api['S1'].post('/api/nesting/works/', {'designJobId': 'D1', 'parts': [{'partId': a['id']}]}, format='json')
        self.assertEqual(no_plate.status_code, 400)
        self.assertEqual(NestingWork.objects.count(), 0)                               # nothing half made
        # an external work (no parts) still works the old way, now with the timer too
        ext = self.api['S1'].post('/api/nesting/works/', {'projectType': 'external', 'customerName': 'ABC', 'taskName': 'Flange',
                                                          'quantity': 3, 'sheetId': self.sheet['id']}, format='json').json()
        self.assertEqual(ext['status'], 'requested')
        self.act(ext['id'], 'accept', 'P1')   # not design parts: no drawings to check
        self.act(ext['id'], 'start')
        self.assertEqual(self.act(ext['id'], 'end', quantity=3).json()['status'], 'done')
