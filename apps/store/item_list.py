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
from .models import ItemCategory, ItemMaster, StockBalance, UOMMaster

# code, category, the kinds of item that belong in it (shown to the client as examples)
CATEGORIES = [
    ('PLT', 'Plates & Sheets', 'Plate, Sheet, Coil, Circle, Perforated sheet, Chequered plate'),
    ('PIP', 'Pipes & Tubes', 'Seamless pipe, Welded / ERW pipe, Square / Rectangular tube, Limpet coil'),
    ('BAR', 'Bars & Sections', 'Round bar, Flat bar, Square bar, Angle, Channel, Beam (ISMB)'),
    ('FIT', 'Pipe Fittings', 'Elbow, Bend, Tee, Reducer, Cap, Nipple, Coupling, Union, Plug, Ferrule'),
    ('FLG', 'Flanges', 'Slip-on, Blind, Weld neck, Plate flange, Gearbox flange'),
    ('VLV', 'Valves', 'Ball valve, Butterfly valve, Gate valve, NRV, Overflow valve, Solenoid valve'),
    ('FAS', 'Fasteners', 'Hex bolt, Allen cap screw, CSK screw, Grub screw, Hex nut, Nylock nut, Dome nut, Washer, Stud'),
    ('WLD', 'Welding Consumables', 'Welding rod / electrode, TIG filler wire, MIG wire, Tungsten electrode, Welding gas'),
    ('BRS', 'Bearings & Seals', 'Bearing, Plummer block / housing, Oil seal, O-ring, Gasket, Gland packing, PTFE bush'),
    ('DRV', 'Motors & Gear Boxes', 'Electric motor, Gear box, Coupling, Sprocket, Chain, Pulley, V-belt, Timing belt'),
    ('PMP', 'Pumps', 'Gear pump, Centrifugal pump, Pump set'),
    ('ELE', 'Electrical', 'Cable / wire, MCB, Contactor, Switch, Panel, Lug, Sensor, Light'),
    ('MCN', 'Laser & Plasma Consumables', 'Nozzle, Electrode, Shield, Swirl ring, Lens'),
    ('ABR', 'Cutting & Grinding', 'Cutting disc, Grinding wheel, Flap disc, Drill bit, Hole saw, Cutter'),
    ('TLS', 'Tools', 'Hand tool, Power tool, Measuring tool, Spanner, Hammer'),
    ('CHM', 'Paints, Oils & Chemicals', 'Paint, Primer, Thinner, Oil, Grease, Pickling paste'),
    ('HOS', 'Hoses & Flexibles', 'Flexible hose, Corrugated pipe, Bellow / expansion joint'),
    ('PLS', 'Plastic Pipes & Fittings', 'PVC pipe, UPVC fitting, Clamp'),
    ('CST', 'Castings', 'C.I. casting, Gun metal casting'),
    ('CNV', 'Conveyor Parts', 'Conveyor belt, Wire mesh, Roller'),
    ('SAF', 'Safety Items', 'Gloves, Goggles, Helmet, Shoes, Mask'),
    ('PKG', 'Packing Material', 'Stretch film, Wooden box, Tape'),
    ('STY', 'Stationery & Office', 'Paper, File, Pen, Printer cartridge'),
    ('GEN', 'Others', 'Anything that fits no group above'),
]
MATERIALS = ['SS304', 'SS304L', 'SS316', 'SS316L', 'SS310', 'SS202', 'SS308L', 'MS', 'GI', 'CI', 'Aluminium', 'Brass',
             'Copper', 'Gun Metal', 'PVC', 'UPVC', 'PTFE', 'Rubber', 'Nylon', 'Other']
UNITS = ['NOS', 'KG', 'MTR', 'LTR', 'BOX', 'SET', 'PAIR', 'ROLL', 'SQM', 'PKT', 'SHEET', 'LENGTH']
GST_RATES = [0, 5, 12, 18, 28]

# (field, heading); a * marks what every row must have
COLUMNS = [
    ('sr', 'Sr No'),
    ('category', 'Category *'),
    ('sub_category', 'Sub Category / Type'),
    ('name', 'Item Name *'),
    ('size', 'Size / Dimension'),
    ('material', 'Material / Grade'),
    ('brand', 'Brand / Make (Company)'),
    ('unit', 'Unit *'),
    ('qty', 'Stock Qty (today)'),
    ('rate', 'Rate (Rs per unit)'),
    ('location', 'Store Location (Rack / Bin)'),
    ('min_stock', 'Minimum Stock'),
    ('hsn', 'HSN Code'),
    ('gst', 'GST %'),
    ('old_code', 'Old Item Code'),
    ('remarks', 'Remarks'),
]
EXAMPLES = [
    ['1', 'Valves', 'Ball valve', 'Ball Valve', '3/4" NB', 'SS304', 'L&T', 'NOS', 12, 850, 'Rack A-2', 5, '8481', 18, '', ''],
    ['2', 'Fasteners', 'Allen cap screw', 'Allen Cap Screw', 'M10 x 20', 'SS304', 'Unbrako', 'NOS', 128, 15, 'Bin F-4', 20, '7318', 18, '', ''],
    ['3', 'Plates & Sheets', 'Plate', 'Plate', '10 mm', 'SS304', 'Jindal', 'KG', 27.72, 240, 'Plate yard', 50, '7219', 18, '', ''],
    ['4', 'Bearings & Seals', 'Bearing', 'Ball Bearing', '6205 ZZ', '', 'SKF', 'NOS', 5, 350, 'Rack B-1', 2, '8482', 18, '', ''],
    ['5', 'Electrical', 'Cable / wire', 'Copper Flexible Wire', '2.5 sqmm x 2 core', 'Copper', 'Polycab', 'MTR', 90, 42, 'Rack E-3', 20, '8544', 18, '', ''],
    ['6', 'Welding Consumables', 'TIG filler wire', 'TIG Filler Wire', '2.4 mm', 'SS308L', 'ESAB', 'KG', 15, 900, 'Rack W-1', 5, '8311', 18, '', ''],
    ['7', 'Pipes & Tubes', 'Seamless pipe', 'Pipe', '2" NB Sch 10', 'SS316', 'Ratnamani', 'MTR', 18, 1450, 'Pipe rack', 6, '7304', 18, '', ''],
]
HOW_TO = [
    ('One row = one item of one size.', 'એક લાઈન = એક સાઈઝની એક આઈટમ. એ જ આઈટમ બીજી સાઈઝમાં હોય તો નવી લાઈન લખો.'),
    ('Category *: pick from the list (sheet "Categories"). If nothing fits, pick "Others".',
     'Category: લિસ્ટમાંથી પસંદ કરો ("Categories" શીટ). કોઈ ન બેસે તો "Others".'),
    ('Sub Category / Type: what kind of item it is, e.g. Ball valve, Hex bolt, Seamless pipe.',
     'Sub Category: આઈટમનો પ્રકાર, જેમ કે Ball valve, Hex bolt, Seamless pipe.'),
    ('Item Name *: only the name, without size, material or company: "Ball Valve", not "3/4 SS304 Ball Valve L&T".',
     'Item Name: ફક્ત નામ, સાઈઝ / મટીરીયલ / કંપની વગર: "Ball Valve".'),
    ('Size / Dimension: as written on the item: 3/4" NB, M10 x 20, 10 mm, 2.5 sqmm x 2 core, 6205 ZZ.',
     'Size: આઈટમ પર લખેલી સાઈઝ: 3/4" NB, M10 x 20, 10 mm, 6205 ZZ.'),
    ('Material / Grade: SS304, SS316, MS, CI, PVC... Leave blank when it has none.',
     'Material: SS304, SS316, MS, CI, PVC... ન હોય તો ખાલી રાખો.'),
    ('Brand / Make: the company that made it: SKF, L&T, Jindal, Polycab. Blank when not known.',
     'Brand / Make: બનાવનાર કંપની: SKF, L&T, Jindal. ખબર ન હોય તો ખાલી.'),
    ('Unit *: the unit the stock is counted in: NOS, KG, MTR, LTR, BOX, SET...',
     'Unit: જે એકમમાં સ્ટોક ગણો છો: NOS, KG, MTR, LTR, BOX, SET...'),
    ('Stock Qty (today): what is in the store today, in that unit. Write 0 when there is none. '
     'Leave blank to keep the stock the ERP has.', 'Stock Qty: આજે સ્ટોરમાં કેટલું છે. ન હોય તો 0 લખો. ખાલી રાખશો તો ERP નો સ્ટોક બદલાશે નહીં.'),
    ('Rate: purchase rate for one unit, without GST (optional).', 'Rate: એક યુનિટનો ખરીદ ભાવ, GST વગર (જરૂરી નથી).'),
    ('Store Location: where it is kept, e.g. Rack A-2.', 'Store Location: ક્યાં રાખ્યું છે, જેમ કે Rack A-2.'),
    ('Minimum Stock: the ERP warns when the stock goes below this (optional).', 'Minimum Stock: આનાથી ઓછો સ્ટોક થાય તો ERP યાદ કરાવશે.'),
    ('Old Item Code: filled by the ERP for items it already has (several codes = the same item was entered more than '
     'once; the ERP joins them). Do not change it; delete the whole row only for an item the company no longer keeps.', 'Old Item Code: ERP એ ભરેલો છે, બદલશો નહીં. જે આઈટમ હવે નથી રાખતા તેની આખી લાઈન કાઢી નાખો.'),
    ('Yellow cells were guessed by the ERP from the old item name: please check them.',
     'પીળા ખાના ERP એ જૂના નામ પરથી અંદાજે ભર્યા છે: ચકાસી લેજો.'),
    ('See the sheet "Example" for filled rows. Write in the sheet "Items" only.',
     'ભરેલી લાઈન "Example" શીટમાં જુઓ. ફક્ત "Items" શીટમાં લખો.'),
]
GUESS_CATEGORY = [
    ('Laser & Plasma Consumables', r'nozzle|plasma|laser|swirl|shield cap'),
    ('Fasteners', r'bolt|\bnut\b|nuts|screw|allen ?cap|washer|\bstud'),
    ('Pipe Fittings', r'elbow|\bbend|reducer|\btee\b|\bcap\b|nipple|coupling|\bplug|union|socket|ferrule'),
    ('Flanges', r'flange'),
    ('Valves', r'valve'),
    ('Welding Consumables', r'welding rod|electrode|filler|\btig\b|\bmig\b|tungsten|welding wire'),
    ('Bearings & Seals', r'bearing|oil seal|o-?ring|gasket|gland|ptfe|plummer'),
    ('Pumps', r'pump'),
    ('Motors & Gear Boxes', r'motor|gear ?box|v-?belt|timing belt|sprocket|chain|pulley|reducer gear'),
    ('Hoses & Flexibles', r'hose|flexible pipe|bellow|corrugated'),
    ('Plastic Pipes & Fittings', r'\bu?pvc\b'),
    ('Electrical', r'wire|cable|mcb|contactor|switch|panel|\blug|electric|sensor|relay|\blamp|light'),
    ('Cutting & Grinding', r'disc|wheel|drill|cutter|hole saw|blade|abrasive'),
    ('Paints, Oils & Chemicals', r'paint|primer|thinner|\boil\b|grease|lubric|chemical|pickling'),
    ('Castings', r'casting'),
    ('Conveyor Parts', r'conveyor|mesh'),
    ('Safety Items', r'glove|goggle|helmet|shoe|mask|safety|apron'),
    ('Packing Material', r'packing material|packaging|stretch film|\btape\b'),
    ('Stationery & Office', r'stationery|paper|\bpen\b|\bfile\b|cartridge|office'),
    ('Pipes & Tubes', r'pipe|tube|limpet'),
    ('Plates & Sheets', r'plate|sheet|coil|circle'),
    ('Bars & Sections', r'angle|channel|\bflat\b|round bar|\bbar\b|beam|ismb|rhs'),
    ('Tools', r'tool|spanner|hammer|plier|square|tape measure|vernier'),
]
GUESS_MATERIAL = [
    ('SS304L', r'ss\s*-?\s*304\s*l'), ('SS304', r's\.?\s?s\.?\s*-?\s*304'), ('SS316L', r'ss\s*-?\s*316\s*l'),
    ('SS316', r's\.?\s?s\.?\s*-?\s*316'), ('SS310', r'ss\s*-?\s*310'), ('SS202', r'ss\s*-?\s*202'), ('SS308L', r'308\s*l'),
    ('MS', r'\bm\.\s?s\.?|\bms\b'), ('GI', r'\bg\.?i\b'), ('CI', r'\bc\.i\.?|\bci\b'), ('UPVC', r'upvc'), ('PVC', r'\bpvc'),
    ('PTFE', r'ptfe'), ('Copper', r'copper'), ('Brass', r'brass'), ('Aluminium', r'alumin'),
]
# the client's own group codes at the start of the old item names ("ETP 03- ...")
PREFIX_CATEGORY = {
    'ETP': 'Electrical', 'STY': 'Stationery & Office', 'ROD': 'Bars & Sections', 'MRB': 'Bars & Sections',
    'MF': 'Bars & Sections', 'SFB': 'Bars & Sections', 'MA': 'Bars & Sections', 'ISMB': 'Bars & Sections',
    'GBD': 'Cutting & Grinding', 'LBT': 'Paints, Oils & Chemicals', 'OPT': 'Paints, Oils & Chemicals',
    'OTP': 'Paints, Oils & Chemicals', 'WML': 'Welding Consumables', 'SWR': 'Welding Consumables',
    'MWR': 'Welding Consumables', 'ARG': 'Welding Consumables', 'LPG': 'Welding Consumables',
    'NTG': 'Welding Consumables', 'OXC': 'Welding Consumables', 'BRG': 'Bearings & Seals', 'OSL': 'Bearings & Seals',
    'PTP': 'Bearings & Seals', 'FHP': 'Hoses & Flexibles', 'TSL': 'Tools', 'TLS': 'Tools', 'VBT': 'Motors & Gear Boxes',
    'GB': 'Motors & Gear Boxes', 'MTR': 'Motors & Gear Boxes', 'NPP': 'Pipe Fittings', 'PFV': 'Pipe Fittings',
    'RED': 'Pipe Fittings', 'SELB': 'Pipe Fittings', 'SCP': 'Pipe Fittings', 'PLG': 'Pipe Fittings',
    'ALN': 'Fasteners', 'MSB': 'Fasteners', 'HB': 'Fasteners', 'HN': 'Fasteners', 'CSW': 'Fasteners',
    'NYN': 'Fasteners', 'FW': 'Fasteners', 'DN': 'Fasteners', 'GRB': 'Fasteners', 'SAC': 'Fasteners',
    'LSP': 'Laser & Plasma Consumables', 'NZ': 'Laser & Plasma Consumables', 'PMP': 'Pumps', 'PKM': 'Packing Material',
    'SSP': 'Pipes & Tubes', 'MSP': 'Pipes & Tubes', 'RHS': 'Pipes & Tubes', 'PLT': 'Plates & Sheets',
}
LIST_KIND = 'Store item list'
OLD_PREFIX = re.compile(r'^\s*[A-Z]{1,5}\s?\d{0,3}\s*-\s*')     # "PFV 02- " in the old item names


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


def categories():
    """The categories the format offers: the standard list, then ones made by earlier item lists."""
    known = {norm(n) for _, n, _ in CATEGORIES}
    extra = [(c.code, c.name, c.description.replace(LIST_KIND, '').strip(' :'))
             for c in ItemCategory.objects.filter(description__startswith=LIST_KIND).order_by('name') if norm(c.name) not in known]
    return CATEGORIES + extra


def full_name(name, size, material, brand):
    out = name
    for part in (size, material):
        if part and norm(part) not in norm(out):
            out = f'{out} {part}'
    if brand and norm(brand) not in norm(out):
        out = f'{out} ({brand})'
    return out[:200]


def guess(pattern_list, *texts):
    blob = ' '.join(t for t in texts if t).lower()
    return next((value for value, pat in pattern_list if re.search(pat, blob)), '')


# --------------------------------------------------------------------------- the Excel format
def build_format(prefill=False):
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.datavalidation import DataValidation

    head_fill = PatternFill('solid', fgColor='1F4E79')
    head_font = Font(bold=True, color='FFFFFF')
    guess_fill = PatternFill('solid', fgColor='FFF2CC')
    thin = Side(style='thin', color='BFBFBF')
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    widths = [7, 24, 22, 34, 20, 16, 22, 9, 15, 15, 22, 14, 11, 8, 24, 24]
    cats = categories()

    wb = Workbook()
    items = wb.active
    items.title = 'Items'
    example = wb.create_sheet('Example')
    for ws in (items, example):
        ws.append([h for _, h in COLUMNS])
        for i, w in enumerate(widths):
            ws.column_dimensions[chr(65 + i)].width = w
        for cell in ws[1]:
            cell.fill, cell.font, cell.border = head_fill, head_font, box
            cell.alignment = Alignment(vertical='center', wrap_text=True)
        ws.row_dimensions[1].height = 30
        ws.freeze_panes = 'B2'
    for row in EXAMPLES:
        example.append(row)

    rows = 0
    if prefill:
        stock = {}
        for code, qty in StockBalance.objects.values_list('item_code', 'quantity'):
            stock[(code or '').lower()] = stock.get((code or '').lower(), 0) + float(qty or 0)
        cat_names = {norm(n): n for _, n, _ in cats}
        groups = {}
        for it in ItemMaster.objects.exclude(status='Inactive').order_by('category', 'item_name'):
            name = it.base_name or OLD_PREFIX.sub('', it.item_name or '').strip() or it.item_name
            unit = (it.uom or '').upper() if re.fullmatch(r'[A-Za-z. ]{1,12}', it.uom or '') else ''
            key = (norm(name), norm(it.size), norm(it.material_grade), norm(it.brand_make))
            groups.setdefault(key, []).append((name, unit, it))
        for members in groups.values():
            # the client's own code first (not the ITM-... ones an old import made up)
            members.sort(key=lambda m: (m[2].item_code.upper().startswith('ITM-'), len(m[2].item_code)))
            name, unit, it = members[0]
            unit = unit or next((m[1] for m in members if m[1]), '')
            category = next((cat_names[norm(m[2].category)] for m in members if norm(m[2].category) in cat_names), '')
            guessed_cat = not category
            if guessed_cat:
                prefix = (re.match(r'^\s*([A-Z]{1,5})', it.item_name or '') or [None, ''])[1]
                # the name says most; the old category is often wrong, so it only comes after the old code
                category = (guess(GUESS_CATEGORY, it.item_name) or PREFIX_CATEGORY.get(prefix, '')
                            or guess(GUESS_CATEGORY, it.category) or 'Others')
            material = it.material_grade or guess(GUESS_MATERIAL, it.item_name)
            qty = sum(stock.get((m[2].item_code or '').lower(), 0) for m in members)
            rows += 1
            items.append([rows, category, it.sub_category, name, it.size, material, it.brand_make, unit or 'NOS',
                          qty if qty else None, it.unit_cost or None, '', it.minimum_stock or None,
                          '' if it.hsn_sac in ('7219', '72193200') else it.hsn_sac, it.gst_rate,
                          ', '.join(m[2].item_code for m in members), ''])
            r = items.max_row
            if guessed_cat:
                items.cell(r, 2).fill = guess_fill
            if material and not it.material_grade:
                items.cell(r, 6).fill = guess_fill
            if not unit or len({m[1] for m in members if m[1]}) > 1:      # unknown, or the copies disagree
                items.cell(r, 8).fill = guess_fill

    lists = wb.create_sheet('Categories')
    lists.append(['Code', 'Category', 'What goes in it'])
    for c in cats:
        lists.append(list(c))
    for cell in lists[1]:
        cell.fill, cell.font = head_fill, head_font
    lists.column_dimensions['A'].width, lists.column_dimensions['B'].width, lists.column_dimensions['C'].width = 8, 28, 90
    lists.freeze_panes = 'A2'

    choices = wb.create_sheet('Lists')
    choices.append(['Material', 'Unit', 'GST %'])
    for i in range(max(len(MATERIALS), len(UNITS), len(GST_RATES))):
        choices.append([MATERIALS[i] if i < len(MATERIALS) else None, UNITS[i] if i < len(UNITS) else None,
                        GST_RATES[i] if i < len(GST_RATES) else None])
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

    def drop(col, source, prompt):
        dv = DataValidation(type='list', formula1=source, allow_blank=True, showErrorMessage=True, errorStyle='warning',
                            errorTitle='Not in the list', error='This value is not in the list. Keep it anyway?')
        dv.promptTitle, dv.prompt, dv.showInputMessage = 'Pick from the list', prompt, True
        items.add_data_validation(dv)
        dv.add(f'{col}2:{col}{last}')

    drop('B', f"=Categories!$B$2:$B${len(cats) + 1}", 'Category of the item (see sheet Categories)')
    drop('F', f"=Lists!$A$2:$A${len(MATERIALS) + 1}", 'Material / grade, blank when none')
    drop('H', f"=Lists!$B$2:$B${len(UNITS) + 1}", 'Unit the stock is counted in')
    drop('N', f"=Lists!$C$2:$C${len(GST_RATES) + 1}", 'GST rate')
    items['D1'].comment = Comment('Only the name: no size, material or company.', 'ERP')
    items['I1'].comment = Comment('Stock in the store today, in the unit of column H. 0 when none; blank keeps the ERP stock.', 'ERP')
    items['O1'].comment = Comment('Filled by the ERP for items it already has. Do not change.', 'ERP')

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
    rules = [('sub_category', r'sub'), ('category', r'categ'), ('name', r'item name|^name|particular|description'),
             ('size', r'size|dimension'), ('material', r'material|grade|moc'), ('brand', r'brand|make|company'),
             ('min_stock', r'min'), ('unit', r'unit|uom'), ('qty', r'stock|qty|quantity'), ('rate', r'rate|price|cost'),
             ('location', r'location|rack|bin'), ('hsn', r'hsn'), ('gst', r'gst'), ('old_code', r'code'),
             ('remarks', r'remark|note'), ('sr', r'^sr|^no')]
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
    cats = {norm(n): (code, n) for code, n, _ in categories()}
    for c in ItemCategory.objects.all():
        cats.setdefault(norm(c.name), (c.code, c.name))
    units = {u.upper() for u in UNITS} | {u.upper() for u in UOMMaster.objects.values_list('code', flat=True)}
    by_code = {i.item_code.lower(): i for i in ItemMaster.objects.all()}
    by_key, by_name = {}, {}
    for i in by_code.values():
        if i.base_name:
            by_key.setdefault('|'.join(norm(x) for x in (i.category, i.base_name, i.size, i.material_grade, i.brand_make)), i)
        by_name.setdefault(norm(i.item_name), i)
    seen, used, plan = {}, set(), []
    for r in rows:
        errors, notes = [], []
        name = text(r.get('name'))
        category = text(r.get('category'))
        size, material, brand = text(r.get('size')), text(r.get('material')), text(r.get('brand'))
        unit = text(r.get('unit')).upper().rstrip('.')
        old_code = text(r.get('old_code'))
        if not name:
            errors.append('Item Name is empty')
        if not category:
            errors.append('Category is empty')
        elif norm(category) not in cats:
            notes.append(f'new category "{category}"')
        else:
            category = cats[norm(category)][1]
        if not unit:
            errors.append('Unit is empty')
        elif unit not in units:
            notes.append(f'new unit "{unit}"')
        nums = {}
        for key, label in (('qty', 'Stock Qty'), ('rate', 'Rate'), ('min_stock', 'Minimum Stock'), ('gst', 'GST %')):
            try:
                nums[key] = number(r.get(key))
            except ValueError:
                errors.append(f'{label} "{text(r.get(key))}" is not a number')
                continue
            if nums[key] is not None and nums[key] < 0:
                errors.append(f'{label} cannot be below 0')
        key = '|'.join(norm(x) for x in (category, name, size, material, brand))
        if name and key in seen:
            errors.append(f'same item as row {seen[key]}')
        seen.setdefault(key, r['row'])
        codes = [c.strip() for c in re.split(r'[,;]', old_code) if c.strip()]
        found = [by_code[c.lower()] for c in codes if c.lower() in by_code]
        item = found[0] if found else None
        if not item and not codes:
            item = by_key.get(key) or by_name.get(norm(full_name(name, size, material, brand)))
        both = [i for i in ([item] if item else []) + found[1:] if i.pk in used]
        if both:
            errors.append(f'item {both[0].item_code} is already on another row')
        used.update(i.pk for i in found or ([item] if item else []))
        if len(found) > 1:
            notes.append(f'{len(found) - 1} duplicate item(s) joined into {item.item_code}')
        plan.append({
            'row': r['row'], 'action': 'error' if errors else ('update' if item else 'new'),
            'code': item.item_code if item else old_code, 'itemId': item.pk if item else '',
            'name': name, 'category': category, 'subCategory': text(r.get('sub_category')), 'size': size,
            'material': material, 'brand': brand, 'unit': unit, 'location': text(r.get('location')),
            'hsn': text(r.get('hsn')), 'remarks': text(r.get('remarks')), **nums,
            'fullName': full_name(name, size, material, brand) if name else '',
            'errors': errors, 'notes': notes, 'oldCode': codes[0] if codes else '',
            'oldCodes': codes, 'merge': [i.pk for i in found[1:]],
        })
    return plan


def summary(plan):
    count = lambda a: sum(1 for p in plan if p['action'] == a)
    return {'rows': len(plan), 'new': count('new'), 'update': count('update'), 'errors': count('error'),
            'joined': sum(len(p['merge']) for p in plan if p['action'] != 'error'),
            'withStock': sum(1 for p in plan if p['action'] != 'error' and p.get('qty') is not None),
            'categories': len({p['category'] for p in plan if p['action'] != 'error'})}


def next_codes():
    taken = {c.lower() for c in ItemMaster.all_objects.values_list('item_code', flat=True)}
    counters = {}

    def make(prefix):
        n = counters.get(prefix, 0)
        while True:
            n += 1
            code = f'{prefix}-{n:04d}'
            if code.lower() not in taken:
                counters[prefix] = n
                taken.add(code.lower())
                return code

    def claim(code):
        if code and code.lower() not in taken:
            taken.add(code.lower())
            return code
        return ''
    return make, claim


def ensure_category(name, cache):
    k = norm(name)
    if k in cache:
        return cache[k]
    known = {norm(n): (code, n, what) for code, n, what in CATEGORIES}
    found = next((c for c in ItemCategory.objects.all() if norm(c.name) == k), None)
    if found:
        if not found.is_active:
            found.is_active, found.deleted_at = True, None
            found.save()
        cache[k] = found.code
        return found.code
    code, label, what = known.get(k, ('', name, ''))
    code = code or re.sub(r'[^A-Z]', '', name.upper())[:3] or 'GEN'
    base, n = code, 1
    while ItemCategory.all_objects.filter(code=code).exists():
        n += 1
        code = f'{base}{n}'
    ItemCategory.objects.create(id=f'CAT-{code}', code=code, name=label[:100], description=f'{LIST_KIND}: {what}'.strip(' :'))
    cache[k] = code
    return code


@transaction.atomic
def save(plan, user='', hide_others=False):
    make_code, claim_code = next_codes()
    cat_cache, done_units = {}, set(UOMMaster.objects.values_list('code', flat=True))
    ref = f'ITEM-LIST-{date.today():%Y%m%d}'
    kept, made, updated, stock_set, merged = set(), 0, 0, 0, 0
    for p in plan:
        if p['action'] == 'error':
            kept.update(c.lower() for c in p.get('oldCodes') or [])
            if p.get('code'):
                kept.add(p['code'].lower())
            continue
        prefix = ensure_category(p['category'], cat_cache)
        if p['unit'] not in done_units:
            UOMMaster.objects.create(id=f"UOM-{p['unit']}"[:64], code=p['unit'], name=p['unit'], description='Unit of measurement')
            done_units.add(p['unit'])
        values = {
            'item_name': p['fullName'], 'base_name': p['name'][:200], 'size': p['size'][:120],
            'material_grade': p['material'][:60], 'brand_make': p['brand'][:100], 'category': p['category'][:100],
            'sub_category': p['subCategory'][:100], 'uom': p['unit'][:30], 'status': 'Active',
        }
        if p.get('rate') is not None:
            values['unit_cost'] = p['rate']
        if p.get('min_stock') is not None:
            values['minimum_stock'] = values['reorder_level'] = p['min_stock']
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
            code = claim_code(p['oldCode']) or make_code(prefix)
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
        # the list is now the whole item master: old categories that hold no item any more go (the standard ones stay)
        in_use = {norm(c) for c in ItemMaster.objects.exclude(status='Inactive').values_list('category', flat=True)}
        in_use |= {norm(n) for _, n, _ in CATEGORIES}
        for c in ItemCategory.objects.all():
            if norm(c.name) not in in_use:
                c.delete()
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
