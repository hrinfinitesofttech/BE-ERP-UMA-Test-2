import io

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook, load_workbook
from rest_framework.test import APITestCase

from apps.authentication.models import User

from . import item_list as L
from . import stock as STK
from .models import ItemCategory, ItemMaster, StockBalance

HEAD = [h for _, h in L.COLUMNS]


def xlsx(rows, head=HEAD, sheet='Items'):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(head)
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return SimpleUploadedFile('items.xlsx', out.getvalue())


def row(category='Valves', name='Ball Valve', size='3/4" NB', material='SS304', brand='L&T', unit='NOS', qty=None,
        old_code='', rate=None, location=''):
    return ['', category, '', name, size, material, brand, unit, qty, rate, location, None, '', 18, old_code, '']


def item(code, name, category='1', uom='NOS'):
    return ItemMaster.objects.create(id=code, item_code=code, item_name=name, category=category, uom=uom)


class ItemListTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(User.objects.create(id='U1', username='store1', role_type='admin'))
        ItemCategory.objects.create(id='CAT-1', code='1', name='1')
        ItemCategory.objects.create(id='CAT-OLD', code='OLDBOLT', name='SS 304 Hex Bolts')

    def post(self, rows, **extra):
        return self.client.post('/api/items/item-list-import/', {'file': xlsx(rows), **extra}, format='multipart')

    def test_format_has_the_columns_lists_and_existing_items_once(self):
        item('ETP03-WIRE', 'ETP 03- Copper Flexible Wire', category='2', uom='MTR')
        item('ITM-ETP03WIRE-0009', 'ETP 03- Copper Flexible Wire', category='Electrical Components & Wiring', uom='MTR')
        item('MSB01-BOLT', 'MSB 012- 3/4 X 3 MS Bolt', category='8.7', uom='01/02/2026')
        res = self.client.get('/api/items/item-list-format/?prefill=1')
        self.assertEqual(res.status_code, 200)
        wb = load_workbook(io.BytesIO(b''.join(res.streaming_content) if res.streaming else res.content))
        self.assertEqual(wb.sheetnames[:2], ['How to fill', 'Items'])
        rows = list(wb['Items'].iter_rows(values_only=True))
        self.assertEqual(list(rows[0]), HEAD)
        got = {r[3]: r for r in rows[1:]}
        wire = got['Copper Flexible Wire']                     # the two copies are one row, the client's code first
        self.assertEqual((wire[1], wire[7], wire[14]), ('Electrical', 'MTR', 'ETP03-WIRE, ITM-ETP03WIRE-0009'))
        bolt = got['3/4 X 3 MS Bolt']
        self.assertEqual((bolt[1], bolt[5], bolt[7]), ('Fasteners', 'MS', 'NOS'))
        self.assertIn('Valves', [r[1] for r in wb['Categories'].iter_rows(values_only=True)])
        empty = load_workbook(io.BytesIO(self.client.get('/api/items/item-list-format/').content))
        self.assertEqual(len(list(empty['Items'].iter_rows())), 1)

    def test_check_lists_mistakes_and_changes_nothing(self):
        res = self.post([row(), row(name=''), row(category='', name='Gate Valve'), row(name='Pipe', unit='', qty='ten'),
                         row(qty=-1, name='NRV'), row()])
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertEqual(data['summary']['new'], 1)
        self.assertEqual(data['summary']['errors'], 5)
        errs = [r['errors'] for r in data['rows']]
        self.assertIn('Item Name is empty', errs[1])
        self.assertIn('Category is empty', errs[2])
        self.assertIn('Unit is empty', errs[3])
        self.assertIn('Stock Qty "ten" is not a number', errs[3])
        self.assertIn('Stock Qty cannot be below 0', errs[4])
        self.assertIn('same item as row 2', errs[5])
        self.assertFalse(ItemMaster.objects.filter(base_name='Ball Valve').exists())

    def test_save_makes_updates_joins_sets_stock_and_hides_the_rest(self):
        item('VLV02-BALL', 'VLV 02- 3/4" NB SS 304 Ball Valve', category='SS 304 Hex Bolts')
        item('ITM-VLV-0007', 'VLV 02- 3/4" NB SS 304 Ball Valve')
        item('GONE-1', 'Old thing')
        STK.move('VLV02-BALL', 4, 'Opening Stock', 'T')
        res = self.post([row(old_code='VLV02-BALL, ITM-VLV-0007', qty=12, rate=850, location='Rack A-2'),
                         row(category='Fasteners', name='Allen Cap Screw', size='M10 x 20', brand='Unbrako', qty=128),
                         row(category='Welding Gas', name='Argon Cylinder', size='', material='', brand='', unit='CYL')],
                        apply='1', hideOthers='1')
        self.assertEqual(res.status_code, 200, res.content)
        saved = res.json()['saved']
        self.assertEqual((saved['made'], saved['updated'], saved['joined'], saved['hidden']), (2, 1, 1, 1))
        valve = ItemMaster.objects.get(item_code='VLV02-BALL')
        self.assertEqual((valve.item_name, valve.base_name, valve.size, valve.material_grade, valve.brand_make, valve.category),
                         ('Ball Valve 3/4" NB SS304 (L&T)', 'Ball Valve', '3/4" NB', 'SS304', 'L&T', 'Valves'))
        self.assertEqual(STK.total_for('VLV02-BALL'), 12)
        self.assertEqual(StockBalance.objects.get(item_code='VLV02-BALL').location, 'Rack A-2')
        self.assertEqual(ItemMaster.objects.get(item_code='ITM-VLV-0007').status, 'Inactive')
        self.assertEqual(ItemMaster.objects.get(item_code='GONE-1').status, 'Inactive')
        screw = ItemMaster.objects.get(base_name='Allen Cap Screw')
        self.assertEqual((screw.item_code, STK.total_for(screw.item_code)), ('FAS-0001', 128))
        self.assertEqual(ItemMaster.objects.get(base_name='Argon Cylinder').item_code, 'WEL-0001')
        names = set(ItemCategory.objects.values_list('name', flat=True))
        self.assertTrue({'Valves', 'Fasteners', 'Welding Gas'} <= names)
        self.assertFalse({'1', 'SS 304 Hex Bolts'} & names)       # junk and emptied old categories are gone
        # the same file again changes nothing more
        again = self.post([row(old_code='VLV02-BALL', qty=12)]).json()
        self.assertEqual(again['summary']['update'], 1)

    def test_wrong_file(self):
        res = self.client.post('/api/items/item-list-import/', {'file': SimpleUploadedFile('a.xlsx', b'not excel')},
                               format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.post([], ).status_code, 400)
        bad = self.client.post('/api/items/item-list-import/', {'file': xlsx([['x']], head=['A', 'B'])}, format='multipart')
        self.assertIn('Category', bad.json()['error'])
