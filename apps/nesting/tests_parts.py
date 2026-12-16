from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User

from .tests import design


class DesignPartFlowTests(TestCase):
    """Design uploads part drawings -> Nesting cuts each part -> Production sees it is cut."""

    def setUp(self):
        self.boss = User.objects.create(id='ADM', username='boss', role_type='admin')
        self.api = APIClient()
        self.api.force_authenticate(self.boss)
        design('D1')   # no job-level drawing: its parts carry the drawings

    def add(self, *parts):
        return self.api.post('/api/nesting/parts/', {'designJobId': 'D1', 'parts': list(parts)}, format='json')

    def test_parts_flow_to_nesting_and_production(self):
        res = self.add({'partName': 'Side plate', 'quantity': 4, 'material': 'SS 304', 'thicknessMm': 3,
                        'fileName': 'side.dxf', 'fileUrl': '/api/design-files/a/download/'},
                       {'partName': 'Base', 'fileName': 'base.dxf', 'fileUrl': '/api/design-files/b/download/'})
        self.assertEqual(res.status_code, 201, res.content)
        side, base = res.json()['items']
        self.assertEqual((side['partNo'], base['partNo']), ('P-001', 'P-002'))
        self.assertEqual(side['status'], 'ready')
        # the job shows up for nesting because its parts have drawings
        self.assertIn('D1', [d['id'] for d in self.api.get('/api/nesting/designs/').json()['items']])

        sheet = self.api.post('/api/nesting/sheets/', {'material': 'SS 304', 'thicknessMm': 3, 'quantity': 2}, format='json').json()
        work = self.api.post('/api/nesting/works/', {'designPartId': side['id'], 'quantity': 4}, format='json')
        self.assertEqual(work.status_code, 201, work.content)
        work = work.json()
        self.assertEqual((work['taskName'], work['partNo']), ('P-001 Side plate', 'P-001'))
        self.assertEqual(self.part(side['id'])['status'], 'nesting')

        for action, body in (('take', {'sheetId': sheet['id'], 'quantity': 1}), ('submit', {}), ('accept', {'checked': True}),
                             ('done', {'quantity': 3})):
            res = self.api.post(f"/api/nesting/works/{work['id']}/{action}/", body, format='json')
            self.assertEqual(res.status_code, 200, (action, res.content))
        self.assertEqual((self.part(side['id'])['status'], self.part(side['id'])['cutQty']), ('approved', 3))  # work still open
        self.api.post(f"/api/nesting/works/{work['id']}/done/", {'quantity': 1}, format='json')
        self.assertEqual(self.part(side['id'])['status'], 'cut')
        self.assertEqual(self.part(base['id'])['status'], 'ready')

        # a part that nesting has started cannot be deleted; an untouched one can
        self.assertEqual(self.api.delete(f"/api/nesting/parts/{side['id']}/").status_code, 400)
        self.assertEqual(self.api.delete(f"/api/nesting/parts/{base['id']}/").status_code, 204)

    def part(self, pk):
        return next(p for p in self.api.get('/api/nesting/parts/?designJobId=D1').json()['items'] if p['id'] == pk)

    def test_new_drawing_is_a_new_revision_and_part_numbers_stay_unique(self):
        part = self.add({'partNo': 'A1', 'partName': 'Rib', 'fileUrl': '/x/'}).json()['items'][0]
        res = self.api.patch(f"/api/nesting/parts/{part['id']}/", {'fileUrl': '/y/', 'fileName': 'rib-r1.dxf'}, format='json')
        self.assertEqual(res.json()['revision'], 1)
        self.assertEqual(self.add({'partNo': 'A1', 'partName': 'Copy'}).status_code, 400)
        self.assertEqual(self.add({'partName': ''}).status_code, 400)

    def test_parts_listed_first_and_drawings_uploaded_one_by_one(self):
        res = self.add(*[{'partName': f'Part {n}', 'quantity': 2} for n in range(1, 4)])   # no drawings yet
        self.assertEqual(res.status_code, 201, res.content)
        first = res.json()['items'][0]
        self.assertEqual(first['status'], 'design_pending')
        # Design sees all three; Nesting sees none until a drawing is uploaded
        self.assertEqual(len(self.api.get('/api/nesting/parts/?designJobId=D1&pending=1').json()['items']), 3)
        self.assertEqual(self.api.get('/api/nesting/parts/?designJobId=D1').json()['items'], [])
        self.assertEqual(self.api.post(f"/api/nesting/parts/{first['id']}/start/", {}, format='json').status_code, 404)

        row = self.api.patch(f"/api/nesting/parts/{first['id']}/", {'fileUrl': '/p1/', 'fileName': 'p1.dxf'}, format='json').json()
        self.assertEqual((row['status'], row['revision']), ('ready', 0))       # the first drawing is not a revision
        self.assertEqual([p['id'] for p in self.api.get('/api/nesting/parts/?designJobId=D1').json()['items']], [first['id']])
        row = self.api.patch(f"/api/nesting/parts/{first['id']}/", {'fileUrl': '/p1b/'}, format='json').json()
        self.assertEqual(row['revision'], 1)
        self.assertEqual(self.api.patch(f"/api/nesting/parts/{first['id']}/", {'fileUrl': ''}, format='json').status_code, 400)

    def test_later_uploads_come_below_earlier_ones(self):
        self.add({'partNo': '10', 'partName': 'Base', 'fileUrl': '/a/'}, {'partNo': '9', 'partName': 'Top', 'fileUrl': '/b/'})
        self.add({'partNo': '2', 'partName': 'Rib', 'fileUrl': '/c/'}, {'partName': 'No number', 'fileUrl': '/d/'})
        items = self.api.get('/api/nesting/parts/?designJobId=D1').json()['items']
        self.assertEqual([p['partNo'] for p in items], ['10', '9', '2', 'P-004'])   # upload order, auto number continues


class PartStartTests(TestCase):
    """Start = pick a store sheet and send for approval; cutting is marked done only after approval."""

    def setUp(self):
        self.boss = User.objects.create(id='ADM', username='boss', role_type='admin')
        self.worker = User.objects.create(id='W1', username='worker', role_type='employee')
        design('D1')
        self.boss_api, self.worker_api = APIClient(), APIClient()
        self.boss_api.force_authenticate(self.boss)
        self.worker_api.force_authenticate(self.worker)
        self.part = self.boss_api.post('/api/nesting/parts/', {'designJobId': 'D1', 'parts': [
            {'partName': 'Rib', 'quantity': 6, 'material': 'MS', 'thicknessMm': 5, 'fileUrl': '/f/'}]}, format='json').json()['items'][0]
        self.sheet = self.boss_api.post('/api/nesting/sheets/', {'material': 'MS', 'thicknessMm': 5, 'quantity': 3}, format='json').json()

    def status(self):
        return next(p for p in self.worker_api.get('/api/nesting/parts/').json()['items'] if p['id'] == self.part['id'])

    def test_start_waits_for_approval_then_done(self):
        url = f"/api/nesting/parts/{self.part['id']}/start/"
        self.assertEqual(self.worker_api.post(url, {'sheetId': self.sheet['id'], 'sheets': 9}, format='json').status_code, 400)
        res = self.worker_api.post(url, {'sheetId': self.sheet['id'], 'sheets': 1}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        row = res.json()
        self.assertEqual(row['status'], 'waiting')
        work = row['openWork']['id']
        # not approved yet: cannot be marked done, and the worker cannot approve it
        self.assertEqual(self.worker_api.post(f'/api/nesting/works/{work}/done/', {'quantity': 6}, format='json').status_code, 400)
        self.assertEqual(self.worker_api.post(f'/api/nesting/works/{work}/accept/', {}, format='json').status_code, 403)
        self.assertEqual(self.worker_api.post(url, {'sheetId': self.sheet['id'], 'sheets': 1}, format='json').status_code, 400)

        self.boss_api.post(f'/api/nesting/works/{work}/reject/', {'reason': 'use 6 mm'}, format='json')
        self.assertEqual(self.status()['status'], 'rejected')
        self.assertEqual(self.status()['rejectReason'], 'use 6 mm')
        self.assertEqual(self.worker_api.get('/api/nesting/sheets/').json()['items'][0]['quantity'], 3)   # plate back
        # chosen again: a new request
        again = self.worker_api.post(url, {'sheetId': self.sheet['id'], 'sheets': 1}, format='json').json()['openWork']['id']
        self.assertNotEqual(again, work)
        self.assertEqual(self.worker_api.post(f'/api/nesting/works/{work}/submit/', {}, format='json').status_code, 400)

        self.assertEqual(self.boss_api.post(f'/api/nesting/works/{again}/accept/', {'checked': True}, format='json').status_code, 200)
        self.assertEqual(self.status()['status'], 'approved')
        self.assertEqual(self.worker_api.post(f'/api/nesting/works/{again}/done/', {'quantity': 6}, format='json').status_code, 200)
        self.assertEqual(self.status()['status'], 'cut')
        stock = self.worker_api.get('/api/nesting/sheets/').json()['items'][0]['quantity']
        self.assertEqual(stock, 2)   # the rejected request's plate went back; one taken for the approved one


class ReusableStockTests(TestCase):
    """Left-over pieces from cutting go back into the store and are used again like any sheet."""

    def setUp(self):
        self.boss = User.objects.create(id='ADM', username='boss', role_type='admin')
        self.api = APIClient()
        self.api.force_authenticate(self.boss)
        design('D1')
        self.parts = self.api.post('/api/nesting/parts/', {'designJobId': 'D1', 'parts': [
            {'partName': 'Rib', 'quantity': 4, 'material': 'MS', 'thicknessMm': 5, 'fileUrl': '/f/'},
            {'partName': 'Gusset', 'quantity': 2, 'material': 'MS', 'thicknessMm': 5, 'fileUrl': '/g/'}]},
            format='json').json()['items']
        self.sheet = self.api.post('/api/nesting/sheets/', {'material': 'MS', 'thicknessMm': 5, 'lengthMm': 2500,
                                                            'widthMm': 1250, 'quantity': 3}, format='json').json()

    def start(self, part, sheet, sheets=1):
        res = self.api.post(f"/api/nesting/parts/{part['id']}/start/", {'sheetId': sheet['id'], 'sheets': sheets}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        work = res.json()['openWork']['id']
        self.api.post(f'/api/nesting/works/{work}/accept/', {'checked': True}, format='json')
        return work

    def stock(self):
        return {s['sheetNo']: s for s in self.api.get('/api/nesting/sheets/').json()['items']}

    def test_done_puts_left_overs_back_and_they_are_used_again(self):
        work = self.start(self.parts[0], self.sheet, sheets=2)
        done = f'/api/nesting/works/{work}/done/'
        # cannot hand back every sheet: one was cut; a half-filled left-over row is refused
        self.assertEqual(self.api.post(done, {'quantity': 4, 'returned': 2}, format='json').status_code, 400)
        self.assertEqual(self.api.post(done, {'quantity': 4, 'offcuts': [{'lengthMm': 600}]}, format='json').status_code, 400)
        res = self.api.post(done, {'quantity': 4, 'returned': 1, 'offcuts': [
            {'lengthMm': 800, 'widthMm': 400, 'quantity': 2}, {'lengthMm': '', 'widthMm': '', 'quantity': ''}]}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['status'], 'done')

        stock = self.stock()
        self.assertEqual(stock[self.sheet['sheetNo']]['quantity'], 2)      # 3 - 2 taken + 1 unused put back
        piece = next(s for s in stock.values() if s['isOffcut'])
        self.assertEqual((piece['material'], piece['thicknessMm'], piece['lengthMm'], piece['widthMm'], piece['quantity'],
                          piece['parentNo']), ('MS', 5.0, 800.0, 400.0, 2, self.sheet['sheetNo']))

        # the next part is cut from the left-over piece: it comes off the reusable stock
        work = self.start(self.parts[1], piece)
        self.assertEqual(self.stock()[piece['sheetNo']]['quantity'], 1)
        self.api.post(f'/api/nesting/works/{work}/done/', {'quantity': 2}, format='json')
        kinds = [m['kind'] for m in self.api.get('/api/nesting/sheets/').json()['history']]
        self.assertIn('offcut', kinds)
        self.assertIn('return', kinds)

    def test_reusable_piece_added_by_hand(self):
        url = '/api/nesting/sheets/'
        self.assertEqual(self.api.post(url, {'material': 'SS 304', 'thicknessMm': 3, 'quantity': 1, 'isOffcut': True},
                                       format='json').status_code, 400)   # a piece needs its size
        res = self.api.post(url, {'material': 'SS 304', 'thicknessMm': 3, 'lengthMm': 500, 'widthMm': 300,
                                  'quantity': 3, 'isOffcut': True}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertTrue(res.json()['isOffcut'])
        self.assertTrue(res.json()['sheetNo'].startswith('LP-'))

    def test_every_detail_of_a_sheet_can_be_changed(self):
        sheet = self.api.post('/api/nesting/sheets/', {'material': 'MS', 'thicknessMm': 3, 'lengthMm': 2500,
                                                       'widthMm': 1250, 'quantity': 5, 'location': 'Rack A'},
                              format='json').json()
        other = self.api.post('/api/nesting/sheets/', {'material': 'MS', 'thicknessMm': 5, 'quantity': 1},
                              format='json').json()
        url = f"/api/nesting/sheets/{sheet['id']}/"
        res = self.api.patch(url, {'sheetNo': 'SH-OLD-7', 'material': 'SS 304', 'grade': '2B', 'thicknessMm': 4,
                                   'lengthMm': 3000, 'widthMm': 1500, 'location': 'Rack C', 'quantity': 8},
                             format='json')
        self.assertEqual(res.status_code, 200, res.content)
        row = res.json()
        self.assertEqual((row['sheetNo'], row['material'], row['grade'], row['thicknessMm'], row['lengthMm'],
                          row['widthMm'], row['location'], row['quantity']),
                         ('SH-OLD-7', 'SS 304', '2B', 4, 3000, 1500, 'Rack C', 8))
        kinds = [m['kind'] for m in self.api.get('/api/nesting/sheets/').json()['history']]
        self.assertIn('edit', kinds)
        self.assertIn('add', kinds)
        # a sheet no. used by another sheet, an empty material, and a reduction without a reason are refused
        self.assertEqual(self.api.patch(url, {'sheetNo': other['sheetNo']}, format='json').status_code, 400)
        self.assertEqual(self.api.patch(url, {'material': ''}, format='json').status_code, 400)
        self.assertEqual(self.api.patch(url, {'quantity': 2}, format='json').status_code, 400)
        res = self.api.patch(url, {'quantity': 2, 'reason': 'Counted again'}, format='json')
        self.assertEqual(res.json()['quantity'], 2)
