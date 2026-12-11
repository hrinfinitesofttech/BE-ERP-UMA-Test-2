"""Store stock end to end: every document moves the right item by the right quantity, and never below zero."""
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.store.models import ItemMaster, StockBalance, StockLedgerEntry


class StockFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(id='EMP-STK', username='stk', first_name='S', last_name='K', role_type='admin',
                                        is_superuser=True, is_staff=True)
        self.c = APIClient()
        self.c.force_authenticate(self.user)

    # ---------------------------------------------------------------- helpers
    def item(self, code, opening=0, name=None):
        r = self.c.post('/api/store/items/', {'itemCode': code, 'itemName': name or f'Item {code}', 'itemType': 'Raw Material',
                                              'category': 'RM', 'uom': 'Kg', 'hsnSac': '7219', 'currentStock': opening,
                                              'standardCost': 100}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    def stock(self, code):
        return self.c.get(f'/api/store/items/{code}/').json()['currentStock']

    def grn(self, no, code, qty, status='Accepted', wh='WH-001'):
        return self.c.post('/api/store/grns/', {'grnNumber': no, 'supplierName': 'S', 'warehouseId': wh, 'status': status,
                                                'items': [{'itemCode': code, 'itemName': f'Item {code}', 'receivedQuantity': qty,
                                                           'acceptedQuantity': qty, 'unitPrice': 100}]}, format='json')

    def issue(self, no, code, qty, wh='WH-001'):
        return self.c.post('/api/material-issues/', {'id': no, 'issueNumber': no, 'jobId': 'JOB-1', 'warehouseId': wh,
                                                     'items': [{'itemId': code, 'itemCode': code, 'issuedQuantity': qty}]}, format='json')

    # ---------------------------------------------------------------- tests
    def test_opening_stock_from_item_form_is_kept(self):
        self.item('OPN-1', opening=100)
        self.assertEqual(self.stock('OPN-1'), 100)
        self.assertTrue(StockLedgerEntry.objects.filter(item_code='OPN-1', transaction_type='Opening Stock').exists())

    def test_issue_reduces_stock_and_over_issue_is_refused(self):
        self.item('ISS-1', opening=100)
        self.assertEqual(self.issue('MI-1', 'ISS-1', 30).status_code, 201)
        self.assertEqual(self.stock('ISS-1'), 70)
        r = self.issue('MI-2', 'ISS-1', 71)
        self.assertEqual(r.status_code, 400)
        self.assertIn('in stock 70', r.json()['error'])
        self.assertEqual(self.stock('ISS-1'), 70)
        self.assertFalse(self.c.get('/api/material-issues/MI-2/').status_code == 200)

    def test_issue_never_touches_an_item_whose_code_only_contains_the_text(self):
        self.item('PL-1', opening=10)
        self.item('PL-10', opening=50)
        self.assertEqual(self.issue('MI-3', 'PL-1', 5).status_code, 201)
        self.assertEqual((self.stock('PL-1'), self.stock('PL-10')), (5, 50))

    def test_issue_of_an_item_without_stock_is_refused(self):
        self.item('NOSTK-1')
        r = self.issue('MI-4', 'NOSTK-1', 1)
        self.assertEqual(r.status_code, 400)

    def test_grn_waiting_for_qc_adds_stock_only_once_accepted(self):
        self.item('QC-1')
        self.assertEqual(self.grn('GRN-QC-1', 'QC-1', 40, status='Inspection Pending').status_code, 201)
        self.assertEqual(self.stock('QC-1'), 0)
        r = self.c.post('/api/qc-inspections/', {'id': 'QCI-1', 'grnNumber': 'GRN-QC-1', 'overallResult': 'Partial',
                                                 'items': [{'itemCode': 'QC-1', 'acceptedQuantity': 35, 'rejectedQuantity': 5}]}, format='json')
        self.assertIn(r.status_code, (200, 201), r.content)
        self.assertEqual(self.stock('QC-1'), 35)
        # the same inspection saved again, or "inward" pressed later, adds nothing more
        self.c.post('/api/qc-inspections/', {'id': 'QCI-1', 'grnNumber': 'GRN-QC-1', 'overallResult': 'Partial',
                                             'items': [{'itemCode': 'QC-1', 'acceptedQuantity': 35}]}, format='json')
        self.c.post('/api/store/grns/GRN-QC-1/inward/')
        self.assertEqual(self.stock('QC-1'), 35)

    def test_direct_inward_button_for_a_pending_grn(self):
        self.item('DIR-1')
        self.grn('GRN-DIR-1', 'DIR-1', 12, status='Inspection Pending')
        r = self.c.post('/api/store/grns/GRN-DIR-1/inward/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.stock('DIR-1'), 12)
        self.c.post('/api/store/grns/GRN-DIR-1/inward/')
        self.assertEqual(self.stock('DIR-1'), 12)

    def test_inspection_required_grn_waits_for_qc(self):
        self.item('INS-1')
        body = {'id': 'GRN-INS-1', 'grnNumber': 'GRN-INS-1', 'warehouseId': 'WH-001', 'status': 'Accepted',
                'inspectionRequired': 'Yes', 'items': [{'itemCode': 'INS-1', 'receivedQuantity': 8, 'acceptedQuantity': 8}]}
        r = self.c.post('/api/store/grns/', body, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['status'], 'Inspection Pending')
        self.assertEqual(self.stock('INS-1'), 0)
        self.assertEqual(self.c.post('/api/store/grns/GRN-INS-1/inward/').status_code, 400)
        self.assertEqual(self.stock('INS-1'), 0)
        r = self.c.post('/api/qc-inspections/', {'grnNumber': 'GRN-INS-1', 'overallResult': 'Pass',
                                                 'items': [{'itemCode': 'INS-1', 'acceptedQuantity': 8}]}, format='json')
        self.assertIn(r.status_code, (200, 201), r.content)
        self.assertEqual(self.stock('INS-1'), 8)

    def test_rejected_grn_never_adds_stock(self):
        self.item('REJ-1')
        self.c.post('/api/store/grns/', {'id': 'GRN-REJ-1', 'grnNumber': 'GRN-REJ-1', 'inspectionRequired': 'Yes',
                                         'items': [{'itemCode': 'REJ-1', 'acceptedQuantity': 4}]}, format='json')
        self.c.post('/api/qc-inspections/', {'grnNumber': 'GRN-REJ-1', 'overallResult': 'Fail',
                                             'items': [{'itemCode': 'REJ-1', 'acceptedQuantity': 0, 'rejectedQuantity': 4}]}, format='json')
        self.assertEqual(self.c.get('/api/store/grns/GRN-REJ-1/').json()['status'], 'Rejected')
        self.assertEqual(self.c.post('/api/store/grns/GRN-REJ-1/inward/').status_code, 400)
        self.assertEqual(self.stock('REJ-1'), 0)

    def test_two_lines_of_one_item_are_both_counted(self):
        self.item('TWO-1')
        self.c.post('/api/store/grns/', {'id': 'GRN-TWO-1', 'grnNumber': 'GRN-TWO-1', 'inspectionRequired': 'No', 'status': 'Accepted',
                                         'items': [{'itemCode': 'TWO-1', 'acceptedQuantity': 3}, {'itemCode': 'TWO-1', 'acceptedQuantity': 4}]},
                    format='json')
        self.assertEqual(self.stock('TWO-1'), 7)

    def test_return_transfer_adjustment(self):
        self.item('MOV-1', opening=100)
        self.issue('MI-5', 'MOV-1', 30)
        r = self.c.post('/api/material-returns/', {'id': 'RT-1', 'returnNumber': 'RT-1', 'materialIssueNumber': 'MI-5', 'returnedBy': 'X',
                                                   'warehouseId': 'WH-001', 'items': [{'itemCode': 'MOV-1', 'issuedQuantity': 30, 'returnQuantity': 5}]},
                        format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.stock('MOV-1'), 75)
        # transfer: total stays, the warehouses change
        r = self.c.post('/api/stock-transfers/', {'id': 'TR-1', 'transferNumber': 'TR-1', 'fromWarehouseId': 'WH-001', 'toWarehouseId': 'WH-002',
                                                  'items': [{'itemCode': 'MOV-1', 'quantity': 25}]}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        by_wh = {b.warehouse_id: b.quantity for b in StockBalance.objects.filter(item_code='MOV-1')}
        self.assertEqual(by_wh, {'WH-001': 50, 'WH-002': 25})
        self.assertEqual(self.stock('MOV-1'), 75)
        # more than the source warehouse holds is refused
        r = self.c.post('/api/stock-transfers/', {'id': 'TR-2', 'transferNumber': 'TR-2', 'fromWarehouseId': 'WH-002', 'toWarehouseId': 'WH-001',
                                                  'items': [{'itemCode': 'MOV-1', 'quantity': 26}]}, format='json')
        self.assertEqual(r.status_code, 400)
        # adjustment: counted 45 in WH-001 (server had 50) -> -5, even if the screen sent an old system quantity
        r = self.c.post('/api/stock-adjustments/', {'id': 'AD-1', 'adjustmentNumber': 'AD-1', 'warehouseId': 'WH-001', 'itemCode': 'MOV-1',
                                                    'itemName': 'Item MOV-1', 'systemQuantity': 999, 'physicalQuantity': 45, 'unitPrice': 100}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['differenceQuantity'] if 'differenceQuantity' in r.json() else r.json()['difference_quantity'], -5)
        self.assertEqual(self.stock('MOV-1'), 70)
        led = StockLedgerEntry.objects.get(reference_number='AD-1')
        self.assertEqual((led.outward_quantity, led.closing_quantity), (5, 70))

    def test_deleting_an_issue_gives_the_stock_back_and_restore_takes_it_again(self):
        self.item('DEL-1', opening=20)
        self.issue('MI-6', 'DEL-1', 8)
        self.assertEqual(self.stock('DEL-1'), 12)
        self.assertEqual(self.c.delete('/api/material-issues/MI-6/').status_code, 204)
        self.assertEqual(self.stock('DEL-1'), 20)
        self.assertEqual(self.c.post('/api/material-issues/MI-6/restore/').status_code, 200)
        self.assertEqual(self.stock('DEL-1'), 12)

    def test_a_grn_whose_stock_was_used_cannot_be_deleted(self):
        self.item('USED-1')
        self.grn('GRN-USED-1', 'USED-1', 10)
        self.issue('MI-7', 'USED-1', 8)
        r = self.c.delete('/api/store/grns/GRN-USED-1/')
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.stock('USED-1'), 2)

    def test_item_stock_is_the_sum_of_its_warehouses(self):
        self.item('SUM-1')
        self.grn('GRN-S1', 'SUM-1', 10, wh='WH-001')
        self.grn('GRN-S2', 'SUM-1', 15, wh='WH-002')
        self.assertEqual(self.stock('SUM-1'), 25)
        rows = self.c.get('/api/store/items/').json()
        rows = rows if isinstance(rows, list) else rows['results']
        self.assertEqual(next(x for x in rows if x['itemCode'] == 'SUM-1')['currentStock'], 25)
        # an issue larger than one warehouse but within the total is fine
        self.assertEqual(self.issue('MI-8', 'SUM-1', 20).status_code, 201)
        self.assertEqual(self.stock('SUM-1'), 5)

    def test_a_number_already_used_gets_a_fresh_one_instead_of_being_refused(self):
        self.item('NUM-1', opening=10)
        self.assertEqual(self.issue('ISS-2026-0001', 'NUM-1', 1).status_code, 201)
        r = self.issue('ISS-2026-0001', 'NUM-1', 2)            # the browser counted the same number again
        self.assertEqual(r.status_code, 201, r.content)
        self.assertNotEqual(r.json()['issueNumber'], 'ISS-2026-0001')
        self.assertEqual(self.stock('NUM-1'), 7)

    def test_a_return_needs_its_issue_slip_and_never_exceeds_what_is_left(self):
        self.item('RET-1', opening=50)
        self.issue('MI-R1', 'RET-1', 20)
        ret = lambda no, issue, qty: self.c.post('/api/material-returns/', {
            'id': no, 'returnNumber': no, 'materialIssueNumber': issue, 'warehouseId': 'WH-001',
            'items': [{'itemCode': 'RET-1', 'issuedQuantity': 999, 'returnQuantity': qty}]}, format='json')
        self.assertEqual(ret('RT-A', '', 5).status_code, 400)               # no issue slip
        self.assertEqual(ret('RT-B', 'MI-NOPE', 5).status_code, 400)        # unknown issue slip
        self.assertEqual(ret('RT-C', 'MI-R1', 21).status_code, 400)         # more than issued (the 999 sent is ignored)
        rd = ret('RT-D', 'MI-R1', 15)
        self.assertEqual(rd.status_code, 201, rd.content)
        r = ret('RT-E', 'MI-R1', 6)                                          # only 5 left on that slip
        self.assertEqual(r.status_code, 400)
        self.assertIn('at most 5', r.json()['error'])
        self.assertEqual(self.stock('RET-1'), 45)


class ScrapRegisterTests(TestCase):
    """Scrap entries are kept on the server with everything the register shows, and get a free number."""
    def setUp(self):
        self.user = User.objects.create(id='EMP-SCR', username='scr', first_name='Store', last_name='Lead', role_type='admin',
                                        is_superuser=True, is_staff=True)
        self.c = APIClient()
        self.c.force_authenticate(self.user)

    def test_scrap_entry_round_trip(self):
        body = {'scrapNumber': 'SCR-1', 'entryDate': '2026-12-04', 'itemCode': 'PL-1', 'itemName': 'SS Plate', 'quantity': 12, 'uom': 'Kg',
                'source': 'Production Scrap', 'jobId': 'JOB-9', 'reason': 'Offcut', 'warehouseId': 'WH-9', 'warehouseName': 'Scrap Yard',
                'estimatedValue': 600}
        r = self.c.post('/api/scrap/', body, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        again = self.c.post('/api/scrap/', body, format='json')          # same number from the browser again
        self.assertEqual(again.status_code, 201, again.content)
        self.assertNotEqual(again.json()['scrapNumber'], 'SCR-1')
        rows = self.c.get('/api/scrap/').json()
        rows = rows if isinstance(rows, list) else rows['results']
        first = next(x for x in rows if x['scrapNumber'] == 'SCR-1')
        self.assertEqual((first['itemName'], first['jobId'], first['reason'], first['warehouseName'], first['date'], first['createdBy']),
                         ('SS Plate', 'JOB-9', 'Offcut', 'Scrap Yard', '2026-12-04', 'Store Lead'))
        self.assertEqual(self.c.post('/api/scrap/', {**body, 'quantity': 0}, format='json').status_code, 400)
