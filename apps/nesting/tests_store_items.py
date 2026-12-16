from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.store import stock as STK
from apps.store.models import ItemMaster, StockLedgerEntry

from .models import NestingSheet
from .tests import design


def plate(code, name, stock, **kw):
    it = ItemMaster.objects.create(id=code, item_code=code, item_name=name, category='Raw Material',
                                   sub_category='MS Plate', **kw)
    if stock:
        STK.move(code, stock, 'Opening Stock', code, name=name, item=it)
    return it


class StoreItemsInNestingPickerTests(TestCase):
    """Store items whose Location is the Nesting store are listed with the nesting sheets and can be taken."""

    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(User.objects.create(id='ADM', username='boss', role_type='admin'))
        # 5mm 2500x1250 MS plate = 122.656 kg; 3 plates in stock
        plate('MS-PLT-001', 'MS Plate 5mm 2500x1250', 367.968, uom='KG', alt_unit='NOS', alt_factor=122.656,
              material_grade='IS 2062', thickness_mm=5, length_mm=2500, width_mm=1250, storage_location='Nesting Store')
        plate('MS-PLT-002', 'MS Plate 6mm', 4, uom='NOS', thickness_mm=6, storage_location='Nesting store')
        plate('MS-PLT-003', 'MS Plate 8mm', 10, uom='NOS', thickness_mm=8, storage_location='Rack A-01')   # not at nesting
        plate('MS-PLT-004', 'MS Plate 10mm', 0, uom='NOS', thickness_mm=10, storage_location='Nesting store')  # no stock
        design('D1')
        self.part = self.api.post('/api/nesting/parts/', {'designJobId': 'D1', 'parts': [
            {'partName': 'Rib', 'quantity': 4, 'material': 'MS', 'thicknessMm': 5, 'fileUrl': '/f/'}]},
            format='json').json()['items'][0]

    def store_items(self):
        return {s['sheetNo']: s for s in self.api.get('/api/nesting/sheets/').json()['storeItems']}

    def test_only_nesting_items_with_stock_are_listed_in_sheets(self):
        got = self.store_items()
        self.assertEqual(sorted(got), ['MS-PLT-001', 'MS-PLT-002'])
        a = got['MS-PLT-001']
        self.assertEqual((a['id'], a['quantity'], a['material'], a['thicknessMm'], a['source']),
                         (f"item:MS-PLT-001", 3, 'MS', 5, 'store'))
        self.assertEqual(got['MS-PLT-002']['quantity'], 4)
        # the nesting store list itself is not mixed with them
        self.assertEqual(self.api.get('/api/nesting/sheets/').json()['items'], [])

    def test_start_cutting_on_a_store_item_takes_it_out_of_the_store(self):
        res = self.api.post(f"/api/nesting/parts/{self.part['id']}/start/", {'sheetId': 'item:MS-PLT-001', 'sheets': 2},
                            format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertAlmostEqual(STK.total_for('MS-PLT-001'), 122.656)              # 2 plates (245.312 kg) went out
        entry = StockLedgerEntry.objects.filter(item_code='MS-PLT-001', transaction_type='Issue to Nesting').get()
        self.assertEqual(entry.reference_number, res.json()['openWork']['number'])
        lot = NestingSheet.objects.get(remarks='From store MS-PLT-001')
        self.assertEqual((lot.quantity, lot.material, lot.thickness_mm), (0, 'MS', 5))   # taken by the work at once
        self.assertEqual(self.store_items()['MS-PLT-001']['quantity'], 1)
        # more than is in the store is refused, and nothing moves
        work = res.json()['openWork']['id']
        self.api.post(f'/api/nesting/works/{work}/reject/', {'reason': 'x'}, format='json')
        again = self.api.post(f"/api/nesting/parts/{self.part['id']}/start/", {'sheetId': 'item:MS-PLT-001', 'sheets': 2},
                              format='json')
        self.assertEqual(again.status_code, 400)
        self.assertAlmostEqual(STK.total_for('MS-PLT-001'), 122.656)

    def test_take_plate_on_a_cutting_work_from_a_store_item(self):
        work = self.api.post('/api/nesting/works/', {'projectType': 'external', 'customerName': 'ABC', 'taskName': 'Flange',
                                                     'quantity': 5}, format='json').json()
        res = self.api.post(f"/api/nesting/works/{work['id']}/take/", {'sheetId': 'item:MS-PLT-002', 'quantity': 1},
                            format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(STK.total_for('MS-PLT-002'), 3)
        self.assertEqual(self.api.post(f"/api/nesting/works/{work['id']}/take/", {'sheetId': 'item:MS-PLT-003', 'quantity': 20},
                                       format='json').status_code, 400)
        self.assertEqual(self.api.post(f"/api/nesting/works/{work['id']}/take/", {'sheetId': 'item:NOPE', 'quantity': 1},
                                       format='json').status_code, 400)
