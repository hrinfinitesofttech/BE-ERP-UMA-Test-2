"""
Store item list (Excel): one format for the whole item master.

The client fills one row per item and size: category, item name, size, material, brand, unit and today's stock.
The ERP gives the format (empty, or filled with the items it already has), checks a filled file row by row, and
saves it: items are made or updated, the counted stock is set, and old items left out of the list can be hidden.
"""
import io
import re
from datetime import date

from django.db import transaction
from rest_framework import permissions, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from . import stock as STK
from .models import ItemMaster, StockBalance, UOMMaster

from . import catalog as C

MATERIALS = C.GRADES + ['SS308L', 'Gun Metal', 'UPVC', 'Other']
UNITS = ['NOS', 'KG', 'MTR', 'LTR', 'BOX', 'PKT', 'SET', 'PAIR', 'ROLL', 'SQM', 'SHEET', 'LENGTH', 'CYL']
GST_RATES = [0, 5, 12, 18, 28]

# (field, heading); a * marks what every row must have
COLUMNS = [
    ('sr', 'Sr No'),
    ('category', 'Category *'),
    ('sub_category', 'Sub Category'),
    ('variant', 'Type / Size'),
    ('name', 'Item Name *'),
    ('material', 'Material Grade'),
    ('thickness', 'Thickness (mm)'),
    ('length', 'Length (mm)'),
    ('width', 'Width (mm)'),
    ('size', 'Other Size / Spec'),
    ('brand', 'Brand / Make'),
    ('unit', 'Unit *'),
    ('qty', 'Stock Qty (today)'),
    ('rate', 'Rate (Rs per unit)'),
    ('location', 'Storage Location'),
    ('min_stock', 'Minimum Stock'),
    ('max_stock', 'Maximum Stock'),
    ('hsn', 'HSN Code'),
    ('gst', 'GST %'),
    ('old_code', 'Old Item Code'),
    ('remarks', 'Remarks'),
]
COL = {k: i + 1 for i, (k, _) in enumerate(COLUMNS)}          # field -> column number
LETTER = {k: chr(64 + n) for k, n in COL.items()}
EXAMPLES = [
    ['1', 'Raw Material', 'MS Plate', '5mm', 'MS Plate', 'IS 2062', 5, 2500, 1250, '', 'Jindal', 'KG', 980, 62, 'Plate yard', 500, 3000, '7208', 18, '', ''],
    ['2', 'Raw Material', 'SS 304 Sheet', '1.5mm', 'SS 304 Sheet', 'SS304', 1.5, 2500, 1250, '', 'Jindal', 'KG', 450, 245, 'Rack A-01', 100, 1000, '7219', 18, '', ''],
    ['3', 'Raw Material', 'SS Pipe', 'Round', 'SS Pipe', 'SS316', '', 6000, '', '2" NB Sch 10', 'Ratnamani', 'MTR', 18, 1450, 'Pipe rack', 6, 60, '7304', 18, '', ''],
    ['4', 'Welding Consumables', 'Welding Rod – SS', '308L', 'SS Welding Rod', 'SS308L', '', '', '', '3.15 x 350', 'D&H', 'KG', 25, 950, 'Rack W-01', 10, 50, '8311', 18, '', 'Packet = 2.5 kg'],
    ['5', 'Hardware & Fasteners', 'Bolt', 'Allen Bolt', 'Allen Bolt', 'SS304', '', 20, '', 'M10', 'Unbrako', 'NOS', 128, 15, 'Bin F-04', 20, 300, '7318', 18, '', ''],
    ['6', 'Mechanical Spares', 'Bearing', 'Ball Bearing', 'Ball Bearing', '', '', '', '', '6205 ZZ', 'SKF', 'NOS', 5, 350, 'Rack B-01', 2, 10, '8482', 18, '', ''],
    ['7', 'Cutting & Grinding', 'Cutting Wheel', '4"', 'Cutting Wheel', '', '', '', '', '', 'Norton', 'NOS', 200, 18, 'Rack C-02', 50, 500, '6804', 18, '', ''],
    ['8', 'Packing Material', '', '', 'Stretch Film', '', '', '', '', '500 mm roll', '', 'ROLL', 10, 350, 'Dispatch', 2, 20, '3920', 18, '', ''],
]
HOW_TO = [
    ('One row = one item of one size.', 'એક લાઈન = એક સાઈઝની એક આઈટમ. એ જ આઈટમ બીજી સાઈઝમાં હોય તો નવી લાઈન લખો.'),
    ('Category *: one of the 10 main categories (sheet "Categories").', 'Category: 10 મુખ્ય કેટેગરીમાંથી એક ("Categories" શીટ).'),
    ('Sub Category: pick the one of that category (the list shows only those). Leave blank only when none fits.',
     'Sub Category: એ કેટેગરીની સબ કેટેગરી પસંદ કરો. કોઈ ન બેસે તો જ ખાલી રાખો.'),
    ('Type / Size: from the sheet "Categories", e.g. 5mm, HR Sheet, 308L, 4". Another size can be written too.',
     'Type / Size: "Categories" શીટમાંથી, જેમ કે 5mm, HR Sheet, 308L, 4". બીજી સાઈઝ પણ લખી શકો.'),
    ('Item Name *: the short name, e.g. MS Plate, SS Welding Rod, Allen Bolt. The ERP adds size, grade and brand to it.',
     'Item Name: ટૂંકું નામ, જેમ કે MS Plate, Allen Bolt. સાઈઝ, ગ્રેડ, કંપની ERP જાતે જોડશે.'),
    ('Material Grade: IS 2062, SS304, SS316... Keep MS and SS, and SS304 and SS316, as separate rows.',
     'Material Grade: IS 2062, SS304, SS316... MS / SS અને SS304 / SS316 અલગ લાઈનમાં રાખો.'),
    ('Thickness / Length / Width (mm): for plates, sheets, pipes, bars. For a plate with all three, the ERP also knows '
     'the kg of one piece (KG <-> NOS).', 'Thickness / Length / Width (mm): પ્લેટ, શીટ, પાઈપ માટે. ત્રણેય લખશો તો ERP એક નંગનું વજન (KG <-> NOS) ગણશે.'),
    ('Other Size / Spec: any other size: M10, 2" NB Sch 10, 6205 ZZ, 3.15 x 350.', 'Other Size: બીજી સાઈઝ: M10, 2" NB Sch 10, 6205 ZZ.'),
    ('Brand / Make: the company that made it. Blank when not known.', 'Brand / Make: બનાવનાર કંપની. ખબર ન હોય તો ખાલી.'),
    ('Unit *: the unit the stock is counted in: KG, NOS, MTR, PKT, BOX...', 'Unit: જે એકમમાં સ્ટોક ગણો છો: KG, NOS, MTR, PKT, BOX...'),
    ('Stock Qty (today): what is in the store today, in that unit. Write 0 when there is none. '
     'Leave blank to keep the stock the ERP has.', 'Stock Qty: આજે સ્ટોરમાં કેટલું છે. ન હોય તો 0 લખો. ખાલી રાખશો તો ERP નો સ્ટોક બદલાશે નહીં.'),
    ('Rate: purchase rate for one unit, without GST (optional).', 'Rate: એક યુનિટનો ખરીદ ભાવ, GST વગર (જરૂરી નથી).'),
    ('Storage Location: rack / bin, e.g. Rack A-01.', 'Storage Location: રેક / બીન, જેમ કે Rack A-01.'),
    ('Minimum / Maximum Stock: the ERP warns below the minimum (optional).', 'Minimum / Maximum Stock: ઓછામાં ઓછો / વધુમાં વધુ સ્ટોક.'),
    ('Old Item Code: filled by the ERP for items it already has. Do not change it; delete the whole row only for an '
     'item the company no longer keeps.', 'Old Item Code: ERP એ ભરેલો છે, બદલશો નહીં. જે આઈટમ હવે નથી રાખતા તેની આખી લાઈન કાઢી નાખો.'),
    ('Yellow cells were guessed by the ERP from the old item name: please check them.',
     'પીળા ખાના ERP એ જૂના નામ પરથી અંદાજે ભર્યા છે: ચકાસી લેજો.'),
    ('See the sheet "Example" for filled rows. Write in the sheet "Items" only.', 'ભરેલી લાઈન "Example" શીટમાં જુઓ. ફક્ત "Items" શીટમાં લખો.'),
]
GUESS_MATERIAL = [
    ('SS304L', r'ss\s*-?\s*304\s*l'), ('SS304', r's\.?\s?s\.?\s*-?\s*304'), ('SS316L', r'ss\s*-?\s*316\s*l'),
    ('SS316', r's\.?\s?s\.?\s*-?\s*316'), ('SS310', r'ss\s*-?\s*310'), ('SS202', r'ss\s*-?\s*202'), ('SS308L', r'308\s*l'),
    ('MS', r'\bm\.\s?s\.?|\bms\b'), ('GI', r'\bg\.?i\b'), ('CI', r'\bc\.i\.?|\bci\b'), ('UPVC', r'upvc'), ('PVC', r'\bpvc'),
    ('PTFE', r'ptfe'), ('Copper', r'copper'), ('Brass', r'brass'), ('Aluminium', r'alumin'),
]
LIST_KIND = 'Store item list'
OLD_PREFIX = re.compile(r'^\s*[A-Z]{1,5}\s?\d{0,4}\s*-\s*')     # "PFV 02- " in the old item names


class ItemListError(Exception):
    pass


def norm(v):
    return re.sub(r'[^a-z0-9]+', '', str(v or '').lower())


def text(v):
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return ' '.join(str(v).replace('_x000D_', ' ').split())


def number(v):
    """None for a blank cell; ValueError for text that is no number."""
    t = text(v).replace(',', '')
    if t == '':
        return None
    return float(t)


def catalog_rows():
    """(main, sub, types / sizes, code) for the sheet "Categories": the item categories as set up in the ERP."""
    from .models import ItemCategory
    cats = list(ItemCategory.objects.all().order_by('sort_order', 'name'))
    mains = [c for c in cats if not c.parent_id]
    if not any(C.norm(c.name) in C.MAINS for c in mains):
        return [(main, sub, ', '.join(opts), scode) for _, main, subs in C.CATALOG for scode, sub, opts in subs] + \
            [(main, '', '', code) for code, main, subs in C.CATALOG if not subs]
    out = []
    for m in mains:
        subs = [c for c in cats if c.parent_id == m.id]
        out += [(m.name, c.name, ', '.join(x for x in c.options.splitlines() if x.strip()), c.code) for c in subs]
        if not subs:
            out.append((m.name, '', '', m.code))
    return out


def guess(pattern_list, *texts):
    blob = ' '.join(t for t in texts if t).lower()
    return next((value for value, pat in pattern_list if re.search(pat, blob)), '')


def _g(v):
    return None if v in (None, 0, 0.0) else v


# --------------------------------------------------------------------------- the Excel format
def build_format(prefill=False):
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation

    head_fill = PatternFill('solid', fgColor='1F4E79')
    head_font = Font(bold=True, color='FFFFFF')
    guess_fill = PatternFill('solid', fgColor='FFF2CC')
    need_fill = PatternFill('solid', fgColor='C00000')
    thin = Side(style='thin', color='BFBFBF')
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    widths = [6, 22, 20, 14, 30, 13, 11, 11, 11, 20, 16, 8, 13, 13, 16, 11, 11, 10, 7, 24, 24]
    rows_cat = catalog_rows()
    mains = list(dict.fromkeys(r[0] for r in rows_cat))

    wb = Workbook()
    items = wb.active
    items.title = 'Items'
    example = wb.create_sheet('Example')
    for ws in (items, example):
        ws.append([h for _, h in COLUMNS])
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w
        for cell in ws[1]:
            cell.fill, cell.font, cell.border = (need_fill if '*' in str(cell.value) else head_fill), head_font, box
            cell.alignment = Alignment(vertical='center', wrap_text=True)
        ws.row_dimensions[1].height = 32
        ws.freeze_panes = 'C2'
    for row in EXAMPLES:
        example.append(row)

    rows = 0
    if prefill:
        stock = {}
        for code, qty in StockBalance.objects.values_list('item_code', 'quantity'):
            stock[(code or '').lower()] = stock.get((code or '').lower(), 0) + float(qty or 0)
        location = dict(StockBalance.objects.exclude(location='').values_list('item_code', 'location'))
        groups = {}
        for it in ItemMaster.objects.exclude(status='Inactive').order_by('category', 'sub_category', 'item_name'):
            name = it.base_name or OLD_PREFIX.sub('', it.item_name or '').strip() or it.item_name
            unit = (it.uom or '').upper() if re.fullmatch(r'[A-Za-z. ]{1,12}', it.uom or '') else ''
            key = (norm(name), norm(it.variant), norm(it.size), norm(it.material_grade), norm(it.brand_make),
                   it.thickness_mm, it.length_mm, it.width_mm)
            groups.setdefault(key, []).append((name, unit, it))
        for members in groups.values():
            # the client's own code first (not the ITM-... ones an old import made up)
            members.sort(key=lambda m: (m[2].item_code.upper().startswith('ITM-'), len(m[2].item_code)))
            name, unit, it = members[0]
            unit = unit or next((m[1] for m in members if m[1]), '')
            main, sub = it.category, it.sub_category
            guessed_cat = not C.placed(main, sub) or not main
            if guessed_cat:
                main, sub, _ = C.classify(it.item_name, it.category)
            material = it.material_grade or guess(GUESS_MATERIAL, it.item_name)
            qty = sum(stock.get((m[2].item_code or '').lower(), 0) for m in members)
            rows += 1
            items.append([rows, main, sub, it.variant, name, material, it.thickness_mm, it.length_mm, it.width_mm,
                          it.size, it.brand_make, unit or 'NOS', qty if qty else None, _g(it.unit_cost),
                          it.storage_location or location.get(it.item_code, ''), _g(it.minimum_stock), _g(it.maximum_stock),
                          '' if it.hsn_sac in ('7219', '72193200') else it.hsn_sac, it.gst_rate,
                          ', '.join(m[2].item_code for m in members), ''])
            r = items.max_row
            if guessed_cat:
                items.cell(r, COL['category']).fill = guess_fill
                items.cell(r, COL['sub_category']).fill = guess_fill
            if material and not it.material_grade:
                items.cell(r, COL['material']).fill = guess_fill
            if not unit or len({m[1] for m in members if m[1]}) > 1:      # unknown, or the copies disagree
                items.cell(r, COL['unit']).fill = guess_fill

    lists = wb.create_sheet('Categories')
    lists.append(['Category', 'Sub Category', 'Type / Size (pick or write)', 'Code'])
    for r in rows_cat:
        lists.append(list(r))
    for cell in lists[1]:
        cell.fill, cell.font = head_fill, head_font
    for col, w in zip('ABCD', (24, 26, 70, 10)):
        lists.column_dimensions[col].width = w
    lists.freeze_panes = 'A2'

    choices = wb.create_sheet('Lists')
    choices.append(['Material', 'Unit', 'GST %', 'Main category'])
    for i in range(max(len(MATERIALS), len(UNITS), len(GST_RATES), len(mains))):
        choices.append([MATERIALS[i] if i < len(MATERIALS) else None, UNITS[i] if i < len(UNITS) else None,
                        GST_RATES[i] if i < len(GST_RATES) else None, mains[i] if i < len(mains) else None])
    choices.sheet_state = 'hidden'

    how = wb.create_sheet('How to fill')
    how.append(['How to fill the sheet "Items"', 'શીટ "Items" કેવી રીતે ભરવી'])
    for cell in how[1]:
        cell.fill, cell.font = head_fill, head_font
    for en, gu in HOW_TO:
        how.append([en, gu])
    how.column_dimensions['A'].width, how.column_dimensions['B'].width = 95, 80
    for row in how.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical='top')

    last = max(rows + 1000, 1500)
    n = len(rows_cat) + 1

    def drop(field, source, prompt):
        col = LETTER[field]
        dv = DataValidation(type='list', formula1=source, allow_blank=True, showErrorMessage=True, errorStyle='warning',
                            errorTitle='Not in the list', error='This value is not in the list. Keep it anyway?')
        dv.promptTitle, dv.prompt, dv.showInputMessage = 'Pick from the list', prompt, True
        items.add_data_validation(dv)
        dv.add(f'{col}2:{col}{last}')

    cat = LETTER['category']
    drop('category', f"=Lists!$D$2:$D${len(mains) + 1}", 'Main category of the item')
    # only the sub-categories of the category picked in the same row
    drop('sub_category', f"=OFFSET(Categories!$B$1,MATCH(${cat}2,Categories!$A$2:$A${n},0),0,"
                         f"MAX(1,COUNTIF(Categories!$A$2:$A${n},${cat}2)),1)", 'Sub category of the category in this row')
    drop('material', f"=Lists!$A$2:$A${len(MATERIALS) + 1}", 'Material grade, blank when none')
    drop('unit', f"=Lists!$B$2:$B${len(UNITS) + 1}", 'Unit the stock is counted in')
    drop('gst', f"=Lists!$C$2:$C${len(GST_RATES) + 1}", 'GST rate')
    items[f"{LETTER['name']}1"].comment = Comment('Short name: MS Plate, Allen Bolt. Size, grade and brand go in their own columns.', 'ERP')
    items[f"{LETTER['qty']}1"].comment = Comment('Stock in the store today, in the unit of the Unit column. 0 when none; blank keeps the ERP stock.', 'ERP')
    items[f"{LETTER['old_code']}1"].comment = Comment('Filled by the ERP for items it already has. Do not change.', 'ERP')

    wb.move_sheet('How to fill', offset=-(len(wb.sheetnames) - 1))
    wb.active = wb.sheetnames.index('Items')
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), rows


# --------------------------------------------------------------------------- reading a filled file
def field_of(heading):
    h = text(heading).lower().replace('*', '').strip()
    if not h:
        return None
    for key, label in COLUMNS:
        if h == label.lower().replace('*', '').strip():
            return key
    rules = [('sub_category', r'sub'), ('category', r'categ'), ('variant', r'type'),
             ('name', r'item name|^name|particular|description'), ('thickness', r'thick'), ('length', r'length'),
             ('width', r'width'), ('material', r'material|grade|moc'), ('size', r'size|dimension|spec'),
             ('brand', r'brand|make|company'), ('min_stock', r'min'), ('max_stock', r'max'), ('unit', r'unit|uom'),
             ('qty', r'stock|qty|quantity'), ('rate', r'rate|price|cost'), ('location', r'location|rack|bin'),
             ('hsn', r'hsn'), ('gst', r'gst'), ('old_code', r'code'), ('remarks', r'remark|note'), ('sr', r'^sr|^no')]
    return next((key for key, pat in rules if re.search(pat, h)), None)


def read_rows(upload):
    from openpyxl import load_workbook
    try:
        wb = load_workbook(upload, read_only=True, data_only=True)
    except Exception:
        raise ItemListError('This is not an Excel (.xlsx) file. Please upload the item list format filled in.')
    sheets = [wb['Items']] if 'Items' in wb.sheetnames else wb.worksheets
    for ws in sheets:
        rows = ws.iter_rows(values_only=True)
        for _ in range(5):
            head = next(rows, None)
            if head is None:
                break
            fields = [field_of(h) for h in head]
            if 'name' in fields and 'category' in fields:
                out = []
                for n, r in enumerate(rows, start=2):
                    rec = {}
                    for f, v in zip(fields, r):
                        if f and f not in rec:
                            rec[f] = v
                    if any(text(v) for k, v in rec.items() if k != 'sr'):
                        rec['row'] = n
                        out.append(rec)
                return out
    raise ItemListError('No sheet with the columns "Category" and "Item Name" was found. Please use the item list format.')


# --------------------------------------------------------------------------- checking and saving
def check(rows):
    """Each row with what saving it would do: new / update, or error with the reasons."""
    tree = C.tree()
    units = {u.upper() for u in UNITS} | {u.upper() for u in UOMMaster.objects.values_list('code', flat=True)}
    by_code = {i.item_code.lower(): i for i in ItemMaster.objects.all()}
    by_key, by_name = {}, {}
    for i in by_code.values():
        if i.base_name:
            by_key.setdefault(_key(i.category, i.sub_category, i.base_name, i.variant, i.size, i.material_grade,
                                   i.brand_make, i.thickness_mm, i.length_mm, i.width_mm), i)
        by_name.setdefault(norm(i.item_name), i)
    seen, used, plan = {}, set(), []
    for r in rows:
        errors, notes = [], []
        name = text(r.get('name'))
        category, sub = text(r.get('category')), text(r.get('sub_category'))
        variant, size, material, brand = (text(r.get(k)) for k in ('variant', 'size', 'material', 'brand'))
        unit = text(r.get('unit')).upper().rstrip('.')
        old_code = text(r.get('old_code'))
        if not name:
            errors.append('Item Name is empty')
        if not category:
            errors.append('Category is empty')
        elif norm(category) not in tree:
            errors.append(f'"{category}" is not a main category (see sheet Categories)')
        else:
            category, subs = tree[norm(category)]
            if sub and norm(sub) not in subs:
                errors.append(f'"{sub}" is not a sub category of {category}')
            elif sub:
                sub = subs[norm(sub)]
            elif subs:
                notes.append('no sub category')
        if not unit:
            errors.append('Unit is empty')
        elif unit not in units:
            notes.append(f'new unit "{unit}"')
        nums = {}
        for key, label in (('qty', 'Stock Qty'), ('rate', 'Rate'), ('min_stock', 'Minimum Stock'),
                           ('max_stock', 'Maximum Stock'), ('gst', 'GST %'), ('thickness', 'Thickness'),
                           ('length', 'Length'), ('width', 'Width')):
            try:
                nums[key] = number(r.get(key))
            except ValueError:
                errors.append(f'{label} "{text(r.get(key))}" is not a number')
                continue
            if nums[key] is not None and nums[key] < 0:
                errors.append(f'{label} cannot be below 0')
        t, l, w = nums.get('thickness'), nums.get('length'), nums.get('width')
        key = _key(category, sub, name, variant, size, material, brand, t, l, w)
        if name and key in seen:
            errors.append(f'same item as row {seen[key]}')
        seen.setdefault(key, r['row'])
        full = C.full_name(name, variant, size, material, brand, t, l, w) if name else ''
        codes = [c.strip() for c in re.split(r'[,;]', old_code) if c.strip()]
        found = [by_code[c.lower()] for c in codes if c.lower() in by_code]
        item = found[0] if found else None
        if not item and not codes:
            item = by_key.get(key) or by_name.get(norm(full))
        both = [i for i in ([item] if item else []) + found[1:] if i.pk in used]
        if both:
            errors.append(f'item {both[0].item_code} is already on another row')
        used.update(i.pk for i in found or ([item] if item else []))
        if len(found) > 1:
            notes.append(f'{len(found) - 1} duplicate item(s) joined into {item.item_code}')
        plan.append({
            'row': r['row'], 'action': 'error' if errors else ('update' if item else 'new'),
            'code': item.item_code if item else old_code, 'itemId': item.pk if item else '',
            'name': name, 'category': category, 'subCategory': sub, 'variant': variant, 'size': size,
            'material': material, 'brand': brand, 'unit': unit, 'location': text(r.get('location')),
            'hsn': text(r.get('hsn')), 'remarks': text(r.get('remarks')), **nums,
            'fullName': full, 'errors': errors, 'notes': notes, 'oldCode': codes[0] if codes else '',
            'oldCodes': codes, 'merge': [i.pk for i in found[1:]],
        })
    return plan


def _key(*parts):
    return '|'.join(norm(f'{p:g}' if isinstance(p, float) else p) for p in parts)


def summary(plan):
    count = lambda a: sum(1 for p in plan if p['action'] == a)
    return {'rows': len(plan), 'new': count('new'), 'update': count('update'), 'errors': count('error'),
            'joined': sum(len(p['merge']) for p in plan if p['action'] != 'error'),
            'withStock': sum(1 for p in plan if p['action'] != 'error' and p.get('qty') is not None),
            'categories': len({p['category'] for p in plan if p['action'] != 'error'})}


@transaction.atomic
def save(plan, user='', hide_others=False):
    C.setup(apply=True, move_items=False, remove=False)        # the standard categories are there
    taken = {c.lower() for c in ItemMaster.all_objects.values_list('item_code', flat=True)}
    done_units = set(UOMMaster.objects.values_list('code', flat=True))
    ref = f'ITEM-LIST-{date.today():%Y%m%d}'
    kept, made, updated, stock_set, merged = set(), 0, 0, 0, 0
    for p in plan:
        if p['action'] == 'error':
            kept.update(c.lower() for c in p.get('oldCodes') or [])
            if p.get('code'):
                kept.add(p['code'].lower())
            continue
        if p['unit'] not in done_units:
            UOMMaster.objects.create(id=f"UOM-{p['unit']}"[:64], code=p['unit'], name=p['unit'], description='Unit of measurement')
            done_units.add(p['unit'])
        values = {
            'item_name': p['fullName'], 'base_name': p['name'][:200], 'variant': p['variant'][:60], 'size': p['size'][:120],
            'material_grade': p['material'][:60], 'brand_make': p['brand'][:100], 'category': p['category'][:100],
            'sub_category': p['subCategory'][:100], 'uom': p['unit'][:30], 'status': 'Active',
            'thickness_mm': p.get('thickness'), 'length_mm': p.get('length'), 'width_mm': p.get('width'),
        }
        kg = C.kg_per_piece(p['material'], p.get('thickness'), p.get('length'), p.get('width'))
        if kg and p['unit'] == 'KG':
            values['alt_unit'], values['alt_factor'] = 'NOS', kg          # 1 plate / sheet = kg
        if p['location']:
            values['storage_location'] = p['location'][:100]
        if p.get('rate') is not None:
            values['unit_cost'] = p['rate']
        if p.get('min_stock') is not None:
            values['minimum_stock'] = values['reorder_level'] = p['min_stock']
        if p.get('max_stock') is not None:
            values['maximum_stock'] = p['max_stock']
        if p.get('gst') is not None:
            values['gst_rate'] = p['gst']
        if p['hsn']:
            values['hsn_sac'] = p['hsn'][:50]
        if p['remarks']:
            values['description'] = p['remarks']
        if p['action'] == 'update':
            item = ItemMaster.all_objects.get(pk=p['itemId'])
            for k, v in values.items():
                setattr(item, k, v)
            item.is_active, item.deleted_at = True, None
            item.save()
            updated += 1
        else:
            old = p['oldCode']
            if old and old.lower() not in taken:
                code = old
                taken.add(old.lower())
            else:
                code = C.next_code(C.prefix_for(p['category'], p['subCategory']), taken)
            item = ItemMaster.objects.create(id=code, item_code=code, item_type='Raw Material', **values)
            made += 1
        kept.add(item.item_code.lower())
        if p.get('merge'):
            merged += ItemMaster.objects.filter(pk__in=p['merge']).update(status='Inactive')
        StockBalance.objects.filter(item_code=item.item_code).update(
            item_name=item.item_name, category=item.category, uom=item.uom,
            **({'location': p['location'][:100]} if p['location'] else {}))
        if p.get('qty') is not None:
            diff = p['qty'] - STK.total_for(item.item_code)
            if abs(diff) > 1e-9:
                STK.move(item.item_code, diff, 'Opening Stock' if diff > 0 else 'Stock Count', ref, name=item.item_name,
                         rate=item.unit_cost, by=user, item=item)
                stock_set += 1
            if p['location']:
                StockBalance.objects.filter(item_code=item.item_code).update(location=p['location'][:100])
    hidden = 0
    if hide_others:
        others = [i.pk for i in ItemMaster.objects.exclude(status='Inactive') if i.item_code.lower() not in kept]
        hidden = ItemMaster.objects.filter(pk__in=others).update(status='Inactive') if others else 0
    return {'made': made, 'updated': updated, 'stockSet': stock_set, 'joined': merged, 'hidden': hidden}


# --------------------------------------------------------------------------- API
class ItemListFormatView(APIView):
    """GET /api/items/item-list-format/[?prefill=1]: the Excel format, empty or with the ERP's items in it."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from django.http import HttpResponse
        prefill = str(request.query_params.get('prefill', '')).lower() in ('1', 'true', 'yes')
        data, _ = build_format(prefill=prefill)
        name = 'UMA Store Item List - with current items.xlsx' if prefill else 'UMA Store Item List - format.xlsx'
        res = HttpResponse(data, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        res['Content-Disposition'] = f'attachment; filename="{name}"'
        return res


class ItemListImportView(APIView):
    """POST /api/items/item-list-import/ with file=<xlsx>: checks every row. Add apply=1 to save the good rows,
    and hideOthers=1 to hide the items that are not in the file."""
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        upload = request.FILES.get('file')
        if not upload:
            return Response({'error': 'Choose the filled item list (.xlsx) first.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            plan = check(read_rows(upload))
        except ItemListError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        if not plan:
            return Response({'error': 'The sheet "Items" has no rows.'}, status=status.HTTP_400_BAD_REQUEST)
        flag = lambda k: str(request.data.get(k, '')).lower() in ('1', 'true', 'yes')
        out = {'summary': summary(plan), 'rows': plan}
        if flag('apply'):
            if not any(p['action'] != 'error' for p in plan):
                return Response({**out, 'error': 'No row can be saved: please correct the rows with mistakes.'},
                                status=status.HTTP_400_BAD_REQUEST)
            try:
                out['saved'] = save(plan, getattr(request.user, 'username', ''), hide_others=flag('hideOthers') or flag('hide_others'))
            except STK.StockError as e:
                return Response({**out, 'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(out)
