import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from openpyxl import Workbook, load_workbook
from rest_framework.test import APITestCase

from apps.authentication.models import User

from . import catalog as C
from . import item_list as L
from . import stock as STK
from .models import ItemCategory, ItemMaster, StockBalance, StockLedgerEntry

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


def row(category='Raw Material', sub='MS Plate', variant='5mm', name='MS Plate', material='IS 2062', t=5, l=2500, w=1250,
        size='', brand='Jindal', unit='KG', qty=None, rate=None, location='', old_code=''):
    return ['', category, sub, variant, name, material, t, l, w, size, brand, unit, qty, rate, location, None, None, '',
            18, old_code, '']


def item(code, name, category='1', uom='NOS', **kw):
    return ItemMaster.objects.create(id=code, item_code=code, item_name=name, category=category, uom=uom, **kw)


class CatalogTests(APITestCase):
    def test_setup_keeps_only_the_list_and_moves_items(self):
        ItemCategory.objects.create(id='CAT-1', code='1', name='1')
        ItemCategory.objects.create(id='CAT-OLD', code='OLDBOLT', name='SS 304 Hex Bolts')
        item('A1', 'PLT 06- 4MM MS Plate', category='MS Plates')
        item('A2', 'SSB 02- M12 x 40 SS 304 Hex Bolt', category='SS 304 Hex Bolts')
        item('A3', 'SWR 02- 3.15 x 350MM 308 Superon', category='3')
        item('A4', 'STY 05- Apsara Pencil', category='Stationery & Office Supplies')
        item('A5', 'Hand picked', category='Tools & Safety', sub_category='Hand Tools')
        call_command('setup_store_categories', '--apply', stdout=io.StringIO())
        mains = ItemCategory.objects.filter(parent_id='')
        self.assertEqual(sorted(mains.values_list('name', flat=True)), sorted(n for _, n, _ in C.CATALOG))
        self.assertEqual(ItemCategory.objects.exclude(parent_id='').count(), sum(len(s) for _, _, s in C.CATALOG))
        self.assertFalse(ItemCategory.objects.filter(code__in=['1', 'OLDBOLT']).exists())
        plate = ItemCategory.objects.get(code='MS-PLT')
        self.assertEqual((plate.parent_id, plate.options.splitlines()[:2]), ('CAT-RM', ['2mm', '3mm']))
        got = {i.item_code: (i.category, i.sub_category, i.material_grade) for i in ItemMaster.objects.all()}
        self.assertEqual(got['A1'], ('Raw Material', 'MS Plate', 'IS 2062'))
        self.assertEqual(got['A2'][:2], ('Hardware & Fasteners', 'Bolt'))
        self.assertEqual(got['A3'][:2], ('Welding Consumables', 'Welding Rod – SS'))
        self.assertEqual(got['A4'][:2], ('', ''))                   # stationery is not in the list
        self.assertEqual(got['A5'][:2], ('Tools & Safety', 'Hand Tools'))
        # a second run changes nothing
        out = io.StringIO()
        call_command('setup_store_categories', stdout=out)
        self.assertIn('items moved: 0', out.getvalue())
        self.assertIn('removed: 0', out.getvalue())

    def test_weight_and_name(self):
        self.assertEqual(C.kg_per_piece('IS 2062', 5, 2500, 1250), 122.656)
        self.assertEqual(C.kg_per_piece('SS304', 2, 2500, 1250), 50.0)
        self.assertEqual(C.full_name('MS Plate', '5mm', '', 'IS 2062', 'Jindal', 5, 2500, 1250),
                         'MS Plate 5mm 2500x1250 IS 2062 (Jindal)')


class ItemFormApiTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(User.objects.create(id='U1', username='store1', role_type='admin'))
        C.setup(apply=True, move_items=False)

    def test_new_item_gets_the_code_of_its_sub_category_and_stock_goes_in_by_hand(self):
        body = {'itemName': 'MS Plate 5mm', 'baseName': 'MS Plate', 'category': 'Raw Material', 'subCategory': 'MS Plate',
                'variant': '5mm', 'materialGrade': 'IS 2062', 'thicknessMm': 5, 'lengthMm': 2500, 'widthMm': 1250,
                'uom': 'KG', 'altUnit': 'NOS', 'altFactor': 122.656, 'storageLocation': 'Rack A-01',
                'minimumStock': 100, 'maximumStock': 900, 'openingStock': 245.312}
        res = self.client.post('/api/items/', body, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['itemCode'], 'MS-PLT-001')
        again = self.client.post('/api/items/', {**body, 'itemName': 'MS Plate 5mm 2000x1250', 'openingStock': 0,
                                                 'lengthMm': '', 'itemCode': 'MS-PLT-001'}, format='json')
        self.assertEqual(again.json()['itemCode'], 'MS-PLT-002')        # a typed code already used is not kept
        it = ItemMaster.objects.get(item_code='MS-PLT-001')
        self.assertEqual((it.thickness_mm, it.alt_unit, it.storage_location, it.maximum_stock), (5, 'NOS', 'Rack A-01', 900))
        self.assertEqual(StockBalance.objects.get(item_code='MS-PLT-001').location, 'Rack A-01')
        # 2 plates in by hand = 2 x 122.656 kg
        res = self.client.post(f'/api/items/{it.pk}/stock-in/', {'quantity': 2, 'inAltUnit': True, 'rate': 62,
                                                                 'reference': 'UTF-26-201'}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertAlmostEqual(STK.total_for('MS-PLT-001'), 245.312 + 245.312)
        entry = StockLedgerEntry.objects.filter(item_code='MS-PLT-001', transaction_type='Manual Stock In').get()
        self.assertEqual(entry.reference_number, 'UTF-26-201')
        self.assertEqual(self.client.post(f'/api/items/{it.pk}/stock-in/', {'quantity': 0}, format='json').status_code, 400)
        no_alt = ItemMaster.objects.get(item_code='MS-PLT-002')
        no_alt.alt_unit = ''
        no_alt.save()
        bad = self.client.post(f'/api/items/{no_alt.pk}/stock-in/', {'quantity': 1, 'inAltUnit': True}, format='json')
        self.assertEqual(bad.status_code, 400)

    def test_sub_category_add_rename_and_delete(self):
        res = self.client.post('/api/item-categories/', {'code': 'TYPED', 'name': 'MS Chequered Plate', 'parentId': 'CAT-RM',
                                                         'options': '5mm\n6mm', 'sortOrder': 111}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual((res.json()['code'], res.json()['id']), ('MS-CP', 'CAT-MS-CP'))        # made, not typed
        pk = res.json()['id']
        item('X1', 'MS Chequered Plate 5mm', category='Raw Material', sub_category='MS Chequered Plate')
        ren = self.client.patch(f'/api/item-categories/{pk}/', {'name': 'MS Chequer Plate', 'code': 'NEW'}, format='json')
        self.assertEqual(ren.status_code, 200, ren.content)
        self.assertEqual(ren.json()['code'], 'MS-CP')                                             # code stays
        self.assertEqual(ItemMaster.objects.get(pk='X1').sub_category, 'MS Chequer Plate')
        self.assertEqual(self.client.delete(f'/api/item-categories/{pk}/').status_code, 400)       # item in it
        self.assertEqual(self.client.delete('/api/item-categories/CAT-RM/').status_code, 400)       # has subs
        ItemMaster.objects.filter(pk='X1').update(sub_category='MS Plate')
        self.assertEqual(self.client.delete(f'/api/item-categories/{pk}/').status_code, 204)
        # made again after removal: a new code, the removed one is not given twice
        again = self.client.post('/api/item-categories/', {'name': 'MS Chequer Plate', 'parentId': 'CAT-RM'}, format='json')
        self.assertEqual(again.status_code, 201, again.content)
        self.assertEqual(again.json()['code'], 'MS-CP2')

    def test_category_codes_are_made_unique_and_names_are_not_repeated(self):
        a = self.client.post('/api/item-categories/', {'name': 'Raw Material – SS', 'code': 'RAW'}, format='json')
        self.assertEqual((a.status_code, a.json()['code']), (201, 'RMS'), a.content)
        b = self.client.post('/api/item-categories/', {'name': 'Raw Material SS'}, format='json')
        self.assertEqual(b.status_code, 400)                                     # the same name again
        self.assertIn('already exists', b.json()['error'])
        c = self.client.post('/api/item-categories/', {'name': 'Ready Made Spares'}, format='json')
        self.assertEqual((c.status_code, c.json()['code']), (201, 'RMS2'))       # same letters, next free code
        d = self.client.post('/api/item-categories/', {'name': 'Hardware & Fasteners'}, format='json')
        self.assertEqual(d.status_code, 400)                                     # in the list already
        e = self.client.post('/api/item-categories/', {'name': 'Gaskets'}, format='json')
        self.assertEqual(e.json()['code'], 'GSK')
        same_sub = self.client.post('/api/item-categories/', {'name': 'ms plate', 'parentId': 'CAT-RM'}, format='json')
        self.assertEqual(same_sub.status_code, 400)
        other_main = self.client.post('/api/item-categories/', {'name': 'MS Plate', 'parentId': e.json()['id']}, format='json')
        self.assertEqual(other_main.status_code, 201, other_main.content)       # same name under another main is fine
        ren = self.client.patch(f"/api/item-categories/{c.json()['id']}/", {'name': 'raw material - ss'}, format='json')
        self.assertEqual(ren.status_code, 400)

    def test_the_same_item_is_not_made_twice(self):
        body = {'itemName': 'MS Plate 5mm 2500x1250', 'category': 'Raw Material', 'subCategory': 'MS Plate', 'uom': 'KG'}
        first = self.client.post('/api/items/', body, format='json')
        self.assertEqual(first.status_code, 201, first.content)
        twin = self.client.post('/api/items/', {**body, 'itemName': 'ms plate  5MM 2500X1250'}, format='json')
        self.assertEqual(twin.status_code, 400)
        self.assertEqual(twin.json()['itemCode'], first.json()['itemCode'])
        other = self.client.post('/api/items/', {**body, 'itemName': 'MS Plate 6mm 2500x1250'}, format='json')
        self.assertEqual(other.status_code, 201)
        self.assertNotEqual(other.json()['itemCode'], first.json()['itemCode'])
        # editing one into the other is refused; the code cannot be changed
        clash = self.client.patch(f"/api/items/{other.json()['id']}/", {'itemName': 'MS Plate 5mm 2500x1250'}, format='json')
        self.assertEqual(clash.status_code, 400)
        keep = self.client.patch(f"/api/items/{other.json()['id']}/", {'itemCode': 'XX-1', 'storageLocation': 'R2'}, format='json')
        self.assertEqual((keep.status_code, keep.json()['itemCode']), (200, other.json()['itemCode']))

    def test_item_code_follows_a_category_made_by_hand(self):
        g = self.client.post('/api/item-categories/', {'name': 'Gaskets'}, format='json').json()
        s = self.client.post('/api/item-categories/', {'name': 'PTFE Gasket', 'parentId': g['id']}, format='json').json()
        self.assertEqual(s['code'], 'GSK-PG')
        res = self.client.post('/api/items/', {'itemName': 'PTFE Gasket 2 inch', 'category': 'Gaskets',
                                               'subCategory': 'PTFE Gasket', 'uom': 'NOS'}, format='json')
        self.assertEqual(res.json()['itemCode'], 'GSK-PG-001')

    def test_categories_come_as_a_tree(self):
        res = self.client.get('/api/item-categories/')
        self.assertEqual(res.status_code, 200)
        data = res.json()
        rows = data if isinstance(data, list) else data.get('results', [])
        sub = next(r for r in rows if r['code'] == 'SS4-SHT')
        self.assertEqual((sub['parentId'], sub['name']), ('CAT-RM', 'SS 304 Sheet'))


class ItemListTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(User.objects.create(id='U1', username='store1', role_type='admin'))
        C.setup(apply=True, move_items=False)

    def post(self, rows, **extra):
        return self.client.post('/api/items/item-list-import/', {'file': xlsx(rows), **extra}, format='multipart')

    def test_format_has_the_columns_lists_and_existing_items_once(self):
        item('ETP03-WIRE', 'ETP 03- Copper Flexible 2.5 Sqmm Wire', category='2', uom='MTR')
        item('ITM-ETP03WIRE-0009', 'ETP 03- Copper Flexible 2.5 Sqmm Wire', category='Electrical Components', uom='MTR')
        item('MSB01-BOLT', 'MSB 012- 3/4 X 3 MS Bolt', category='8.7', uom='01/02/2026')
        res = self.client.get('/api/items/item-list-format/?prefill=1')
        self.assertEqual(res.status_code, 200)
        wb = load_workbook(io.BytesIO(res.content))
        self.assertEqual(wb.sheetnames[:2], ['How to fill', 'Items'])
        rows = list(wb['Items'].iter_rows(values_only=True))
        self.assertEqual(list(rows[0]), HEAD)
        c = {k: i for i, (k, _) in enumerate(L.COLUMNS)}
        got = {r[c['name']]: r for r in rows[1:]}
        wire = got['Copper Flexible 2.5 Sqmm Wire']            # the two copies are one row, the client's code first
        self.assertEqual((wire[c['category']], wire[c['sub_category']], wire[c['unit']], wire[c['old_code']]),
                         ('Electrical Items', 'Cable', 'MTR', 'ETP03-WIRE, ITM-ETP03WIRE-0009'))
        bolt = got['3/4 X 3 MS Bolt']
        self.assertEqual((bolt[c['category']], bolt[c['sub_category']], bolt[c['material']], bolt[c['unit']]),
                         ('Hardware & Fasteners', 'Bolt', 'MS', 'NOS'))
        cats = list(wb['Categories'].iter_rows(values_only=True))
        self.assertIn(('Raw Material', 'MS Plate'), [r[:2] for r in cats])
        self.assertIn(('Packing Material', None), [r[:2] for r in cats])
        empty = load_workbook(io.BytesIO(self.client.get('/api/items/item-list-format/').content))
        self.assertEqual(len(list(empty['Items'].iter_rows())), 1)

    def test_check_lists_mistakes_and_changes_nothing(self):
        res = self.post([row(), row(name=''), row(category='', name='Gate Valve'), row(name='Pipe', unit='', qty='ten'),
                         row(qty=-1, name='NRV'), row(), row(category='Valves', name='Ball Valve'),
                         row(sub='SS 304 Sheet', category='Welding Consumables', name='X')])
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()
        self.assertEqual(data['summary']['new'], 1)
        self.assertEqual(data['summary']['errors'], 7)
        errs = [r['errors'] for r in data['rows']]
        self.assertIn('Item Name is empty', errs[1])
        self.assertIn('Category is empty', errs[2])
        self.assertIn('Unit is empty', errs[3])
        self.assertIn('Stock Qty "ten" is not a number', errs[3])
        self.assertIn('Stock Qty cannot be below 0', errs[4])
        self.assertIn('same item as row 2', errs[5])
        self.assertIn('"Valves" is not a main category (see sheet Categories)', errs[6])
        self.assertIn('"SS 304 Sheet" is not a sub category of Welding Consumables', errs[7])
        self.assertFalse(ItemMaster.objects.filter(base_name='MS Plate').exists())

    def test_save_makes_updates_joins_sets_stock_and_hides_the_rest(self):
        item('PLT06-4MM', 'PLT 06- 5MM MS Plate', category='MS Plates')
        item('ITM-PLT-0007', 'PLT 06- 5MM MS Plate')
        item('GONE-1', 'Old thing')
        STK.move('PLT06-4MM', 4, 'Opening Stock', 'T')
        res = self.post([row(old_code='PLT06-4MM, ITM-PLT-0007', qty=980, rate=62, location='Plate yard'),
                         row(category='Hardware & Fasteners', sub='Bolt', variant='Allen Bolt', name='Allen Bolt',
                             material='SS304', t=None, l=20, w=None, size='M10', brand='Unbrako', unit='NOS', qty=128),
                         row(category='Packing Material', sub='', variant='', name='Stretch Film', material='', t=None,
                             l=None, w=None, brand='', unit='ROLL')],
                        apply='1', hideOthers='1')
        self.assertEqual(res.status_code, 200, res.content)
        saved = res.json()['saved']
        self.assertEqual((saved['made'], saved['updated'], saved['joined'], saved['hidden']), (2, 1, 1, 1))
        plate = ItemMaster.objects.get(item_code='PLT06-4MM')
        self.assertEqual((plate.item_name, plate.base_name, plate.variant, plate.material_grade, plate.category,
                          plate.sub_category, plate.alt_unit, plate.alt_factor, plate.storage_location),
                         ('MS Plate 5mm 2500x1250 IS 2062 (Jindal)', 'MS Plate', '5mm', 'IS 2062', 'Raw Material',
                          'MS Plate', 'NOS', 122.656, 'Plate yard'))
        self.assertEqual(STK.total_for('PLT06-4MM'), 980)
        self.assertEqual(StockBalance.objects.get(item_code='PLT06-4MM').location, 'Plate yard')
        self.assertEqual(ItemMaster.objects.get(item_code='ITM-PLT-0007').status, 'Inactive')
        self.assertEqual(ItemMaster.objects.get(item_code='GONE-1').status, 'Inactive')
        bolt = ItemMaster.objects.get(base_name='Allen Bolt')
        self.assertEqual((bolt.item_code, STK.total_for(bolt.item_code), bolt.item_name),
                         ('HW-BLT-001', 128, 'Allen Bolt M10 L 20 SS304 (Unbrako)'))
        self.assertEqual(ItemMaster.objects.get(base_name='Stretch Film').item_code, 'PK-001')
        # the same file again changes nothing more
        again = self.post([row(old_code='PLT06-4MM', qty=980)]).json()
        self.assertEqual(again['summary']['update'], 1)

    def test_wrong_file(self):
        res = self.client.post('/api/items/item-list-import/', {'file': SimpleUploadedFile('a.xlsx', b'not excel')},
                               format='multipart')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(self.post([], ).status_code, 400)
        bad = self.client.post('/api/items/item-list-import/', {'file': xlsx([['x']], head=['A', 'B'])}, format='multipart')
        self.assertIn('Category', bad.json()['error'])
