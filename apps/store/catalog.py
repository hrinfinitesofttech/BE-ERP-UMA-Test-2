"""
UMA Techno Fab store category master: main category -> sub-category -> type / size.

The list is the company's own (MS and SS machinery and fabrication). setup() makes the item categories match it
exactly: these are created or brought back, every other category is removed, and the items are moved into the new
categories by their names. Item codes of new items follow the sub-category: MS-PLT-001.
"""
import re

from django.db import transaction

# main code, main category, [(sub code, sub category, [types / sizes])]
CATALOG = [
    ('RM', 'Raw Material', [
        ('MS-PLT', 'MS Plate', ['2mm', '3mm', '4mm', '5mm', '6mm', '8mm', '10mm', '12mm', '16mm', '20mm']),
        ('MS-SHT', 'MS Sheet', ['HR Sheet', 'CR Sheet', 'GP Sheet']),
        ('MS-PIP', 'MS Pipe', ['Round Pipe', 'Square Pipe', 'Rectangular Pipe']),
        ('MS-SQT', 'MS Square Tube', ['20x20', '25x25', '40x40', '50x50']),
        ('MS-RBR', 'MS Round Bar', ['6mm', '8mm', '10mm', '12mm', '16mm']),
        ('MS-FLT', 'MS Flat', ['25x5', '40x6', '50x6']),
        ('MS-ANG', 'MS Angle', ['25x25', '40x40', '50x50']),
        ('MS-CHN', 'MS Channel', ['C Channel', 'ISMC']),
        ('MS-BEM', 'MS Beam', ['I Beam', 'H Beam']),
        ('MS-PTI', 'MS Patti', ['Flat Patti', 'Round Patti']),
        ('SS4-SHT', 'SS 304 Sheet', ['1mm', '1.2mm', '1.5mm', '2mm', '3mm']),
        ('SS6-SHT', 'SS 316 Sheet', ['1mm', '1.5mm', '2mm', '3mm']),
        ('SS4-PLT', 'SS 304 Plate', ['3mm', '4mm', '5mm', '6mm', '8mm']),
        ('SS6-PLT', 'SS 316 Plate', ['3mm', '5mm', '6mm']),
        ('SS-PIP', 'SS Pipe', ['Round', 'Square', 'Rectangular']),
        ('SS-TUB', 'SS Tube', ['1"', '1.5"', '2"', '3"']),
        ('SS-RBR', 'SS Round Bar', ['6mm', '8mm', '10mm', '12mm']),
        ('SS-FLT', 'SS Flat', ['25x5', '40x6', '50x6']),
        ('SS-ANG', 'SS Angle', ['SS 304 Angle']),
        ('SS-PTI', 'SS Patti', ['SS Flat Patti']),
        ('SS-COL', 'SS Coil', ['SS 304 Coil', 'SS 316 Coil']),
    ]),
    ('WLD', 'Welding Consumables', [
        ('WLD-RMS', 'Welding Rod – MS', ['6013', '7018']),
        ('WLD-RSS', 'Welding Rod – SS', ['308L', '316L']),
        ('WLD-TIG', 'TIG Filler Rod', ['ER308L', 'ER316L', 'ER70S-2']),
        ('WLD-MIG', 'MIG Wire', ['MS MIG Wire', 'SS MIG Wire']),
        ('WLD-ACC', 'Welding Accessories', ['Torch Nozzle', 'Contact Tip', 'Ceramic Cup']),
        ('WLD-GAS', 'Gas', ['Argon', 'CO2', 'Oxygen']),
    ]),
    ('CUT', 'Cutting & Grinding', [
        ('CUT-CWL', 'Cutting Wheel', ['4"', '5"', '7"', '14"']),
        ('CUT-GWL', 'Grinding Wheel', ['4"', '5"', '7"']),
        ('CUT-FLP', 'Flap Disc', ['4"', '5"', '7"']),
        ('CUT-SSD', 'SS Cutting Disc', ['4"', '5"', '7"']),
        ('CUT-BUF', 'Buffing Wheel', ['Cotton', 'Sisal']),
        ('CUT-POL', 'Polishing Material', ['Buffing Compound', 'Emery Paper']),
        ('CUT-DRL', 'Drill Bit', ['HSS', 'Carbide']),
        ('CUT-HSW', 'Hole Saw', ['MS', 'SS']),
    ]),
    ('HW', 'Hardware & Fasteners', [
        ('HW-NUT', 'Nut', ['MS Nut', 'SS Nut']),
        ('HW-BLT', 'Bolt', ['Hex Bolt', 'Allen Bolt']),
        ('HW-WSH', 'Washer', ['Plain Washer', 'Spring Washer']),
        ('HW-SCR', 'Screw', ['Self Tapping', 'Machine Screw']),
        ('HW-STD', 'Stud', ['MS Stud', 'SS Stud']),
        ('HW-ANC', 'Anchor Fastener', ['Wedge Anchor', 'Chemical Anchor']),
        ('HW-RVT', 'Rivet', ['Blind Rivet', 'SS Rivet']),
        ('HW-CLP', 'Clamp', ['Pipe Clamp', 'U Clamp']),
    ]),
    ('EL', 'Electrical Items', [
        ('EL-CBL', 'Cable', ['Power Cable', 'Control Cable']),
        ('EL-SWT', 'Switch', ['Push Button', 'Selector Switch']),
        ('EL-MCB', 'MCB', ['SP', 'DP', 'TP']),
        ('EL-CON', 'Contactor', ['Magnetic Contactor']),
        ('EL-RLY', 'Relay', ['Timer Relay', 'Overload Relay']),
        ('EL-SNS', 'Sensor', ['Proximity', 'Limit Switch']),
        ('EL-MOT', 'Motor', ['AC Motor', 'Gear Motor']),
        ('EL-ACC', 'Electrical Accessories', ['Terminal', 'Connector', 'Cable Gland']),
    ]),
    ('ME', 'Mechanical Spares', [
        ('ME-BRG', 'Bearing', ['Ball Bearing', 'Roller Bearing']),
        ('ME-GBX', 'Gearbox', ['Worm Gearbox', 'Helical Gearbox']),
        ('ME-CHN', 'Chain', ['Roller Chain']),
        ('ME-SPR', 'Sprocket', ['MS Sprocket', 'SS Sprocket']),
        ('ME-CPL', 'Coupling', ['Jaw Coupling', 'Flexible Coupling']),
        ('ME-PUL', 'Pulley', ['V Belt Pulley']),
        ('ME-BLT', 'Belt', ['V Belt', 'Timing Belt']),
        ('ME-SEL', 'Seal', ['Oil Seal', 'Mechanical Seal']),
        ('ME-BSH', 'Bush', ['MS Bush', 'Nylon Bush']),
    ]),
    ('PH', 'Pneumatic & Hydraulic', [
        ('PH-PCY', 'Pneumatic Cylinder', ['Single Acting', 'Double Acting']),
        ('PH-SOV', 'Solenoid Valve', ['5/2', '3/2']),
        ('PH-FRL', 'FRL Unit', ['Filter', 'Regulator', 'Lubricator']),
        ('PH-APP', 'Air Pipe', ['PU Pipe', 'Nylon Pipe']),
        ('PH-HHS', 'Hydraulic Hose', ['High Pressure Hose']),
        ('PH-HFT', 'Hydraulic Fitting', ['Elbow', 'Tee', 'Connector']),
        ('PH-HCY', 'Hydraulic Cylinder', ['Standard Cylinder']),
    ]),
    ('PC', 'Paint & Chemicals', [
        ('PC-PNT', 'Paint', ['Primer', 'Enamel', 'PU Paint']),
        ('PC-THN', 'Thinner', ['NC Thinner', 'PU Thinner']),
        ('PC-CHM', 'Chemical', ['Degreaser', 'Rust Remover']),
        ('PC-ADH', 'Adhesive', ['Epoxy', 'Industrial Adhesive']),
        ('PC-LUB', 'Lubricant', ['Grease', 'Machine Oil']),
        ('PC-CLN', 'Cleaning Material', ['IPA', 'Cleaning Liquid']),
    ]),
    ('TS', 'Tools & Safety', [
        ('TS-HTL', 'Hand Tools', ['Spanner', 'Hammer', 'Plier']),
        ('TS-PTL', 'Power Tools', ['Grinder', 'Drill Machine']),
        ('TS-MTL', 'Measuring Tools', ['Vernier', 'Micrometer', 'Measuring Tape']),
        ('TS-SFE', 'Safety Equipment', ['Helmet', 'Gloves', 'Safety Shoes']),
        ('TS-WSF', 'Welding Safety', ['Welding Helmet', 'Apron']),
        ('TS-FIR', 'Fire Safety', ['Fire Extinguisher']),
    ]),
    ('PK', 'Packing Material', []),
]
GRADES = ['IS 2062', 'SS304', 'SS304L', 'SS316', 'SS316L', 'SS310', 'SS202', 'MS', 'GI', 'CI', 'Aluminium', 'Brass',
          'Copper', 'PVC', 'PTFE', 'Nylon', 'Rubber']
DENSITY = {'MS': 7.85, 'SS': 8.0}        # g/cm3: kg of one plate / sheet = T x L x W (mm) x density / 1e6


def norm(v):
    return re.sub(r'[^a-z0-9]+', '', str(v or '').lower())


MAINS = {norm(name): (code, name) for code, name, _ in CATALOG}
SUBS = {norm(sub): (scode, sub, name) for _, name, subs in CATALOG for scode, sub, _ in subs}


def placed(main, sub):
    """True when (main, sub) is a place in the list: a main category, and a sub-category of it or none."""
    return norm(main) in MAINS and (not str(sub or '').strip() or sub_of(main, sub) is not None)


def main_id(code):
    return f'CAT-{code}'


def sub_of(main, sub):
    """(main name, sub name) when sub belongs to main, else None."""
    hit = SUBS.get(norm(sub))
    return (hit[2], hit[1]) if hit and norm(hit[2]) == norm(main) else None


# ------------------------------------------------------------------ which category an item belongs in, by its name
def _grade(text):
    t = text.lower()
    if re.search(r's\.?\s?s\.?\s*-?\s*316|\b316l?\b', t):
        return 'SS316'
    if re.search(r'\b310s?\b', t):
        return 'SS310'
    if re.search(r'\bs\.?\s?s\b|s\.s\.|stainless|\b30[48]l?\b|ss\d', t):
        return 'SS304'
    if re.search(r'\bm\.?\s?s\b|m\.s\.|mild steel|\bhr\b|\bcr\b|is ?2062', t):
        return 'MS'
    return ''


RULES = [   # (pattern on the item name, sub-category; MS / SS / SS316 variants are picked by the grade)
    (r'tig|filler', 'TIG Filler Rod'),
    (r'\bmig\b', 'MIG Wire'),
    (r'welding (rod|road)|electrode|\b(6013|7018)\b|superon', ('Welding Rod – MS', 'Welding Rod – SS', 'Welding Rod – SS')),
    (r'welding (helmet|glass|apron|screen)|\bapron\b', 'Welding Safety'),
    (r'torch|contact tip|ceramic cup|welding holder|earth clamp|nozzle|electrode tip|swirl ring|shield|tungsten|cathode|\btip\b|gas ring|plasma|laser', 'Welding Accessories'),
    (r'argon|\bco2\b|oxygen|nitrogen|\blpg\b|gas cy|cylinder gas', 'Gas'),
    (r'flap', 'Flap Disc'),
    (r'cutting (wheel|disc|dish)|cut ?off|green dish', ('Cutting Wheel', 'SS Cutting Disc', 'SS Cutting Disc')),
    (r'grinding|grainding|wheel', 'Grinding Wheel'),
    (r'buff', 'Buffing Wheel'),
    (r'emery|polish|compound', 'Polishing Material'),
    (r'drill bit|dril bit|\bhss\b.*drill|drill\b(?!.*machine)', 'Drill Bit'),
    (r'hole ?saw', 'Hole Saw'),
    (r'anchor|fastner|fastener', 'Anchor Fastener'),
    (r'rivet', 'Rivet'),
    (r'washer', 'Washer'),
    (r'\bstud\b|\bstad\b|threaded rod', 'Stud'),
    (r'screw|allen ?cap|allencap|\bcsk\b', 'Screw'),
    (r'bolt', 'Bolt'),
    (r'\bnuts?\b', 'Nut'),
    (r'clamp', 'Clamp'),
    (r'cable|\bcore\b|sq\.?\s?mm|^(?!.*(binding|bynding|tie|rope|mesh|brush)).*wire', 'Cable'),
    (r'push button|switch|selector', 'Switch'),
    (r'\bmcb\b|\bmccb\b|\brccb\b', 'MCB'),
    (r'contactor', 'Contactor'),
    (r'relay', 'Relay'),
    (r'sensor|proximity|limit sw', 'Sensor'),
    (r'gear ?motor|\bmotor\b|\bhp\b', 'Motor'),
    (r'terminal|connector|gland|\blug\b|socket|plug top', 'Electrical Accessories'),
    (r'bearing|\bucf\b|\bucp\b|plummer|brg housing', 'Bearing'),
    (r'gear ?box|reducer gear|nmrv|\bw63\b|\bvf\d|^gear$', 'Gearbox'),
    (r'sprocket|spocket', 'Sprocket'),
    (r'chain', 'Chain'),
    (r'coupling(?!.*(nb|pipe))', 'Coupling'),
    (r'pull?e?y', 'Pulley'),
    (r'v ?-?belt|timing belt|\bbelt\b', 'Belt'),
    (r'seal|\bo[- ]?ring', 'Seal'),
    (r'\bbush', 'Bush'),
    (r'pneumatic cyl|air cyl', 'Pneumatic Cylinder'),
    (r'solenoid', 'Solenoid Valve'),
    (r'\bfrl\b|regulator|lubricator', 'FRL Unit'),
    (r'\bpu pipe|nylon pipe|air pipe|pneumatic pipe', 'Air Pipe'),
    (r'hydraulic hose|high pressure hose', 'Hydraulic Hose'),
    (r'hydraulic (fitting|elbow|tee|connector)', 'Hydraulic Fitting'),
    (r'hydraulic cyl', 'Hydraulic Cylinder'),
    (r'thinner', 'Thinner'),
    (r'paint|primer|enamel|apcolite', 'Paint'),
    (r'degreaser|rust|acid|chemical|pickling|passivation', 'Chemical'),
    (r'adhesive|epoxy|araldite|m-?seal|silicone', 'Adhesive'),
    (r'grease|\boil\b|lubric', 'Lubricant'),
    (r'\bipa\b|cleaning|cotton waste|\bcloth\b', 'Cleaning Material'),
    (r'spanner|hammer|plier|plyar|screw ?driver|wrench|\bfile\b|chisel|allen key|tap ?set|tool bit|\btap\b|\bdie\b|\bcutter\b|\bjack\b|^tools?$', 'Hand Tools'),
    (r'grinder|drill machine|rotary hammer|power tool|cutter machine', 'Power Tools'),
    (r'vernier|micrometer|measuring|tape|try square|gauge', 'Measuring Tools'),
    (r'fire', 'Fire Safety'),
    (r'helmet|glove|goggle|shoe|safety|mask', 'Safety Equipment'),
    (r'packing|packaging|stretch|carton|wooden box', 'Packing Material'),
    (r'\bcoil\b', ('MS Sheet', 'SS Coil', 'SS Coil')),
    (r'sheet', ('MS Sheet', 'SS 304 Sheet', 'SS 316 Sheet')),
    (r'plate|circle', ('MS Plate', 'SS 304 Plate', 'SS 316 Plate')),
    (r'square (pipe|tube)|sq\.? ?(pipe|tube)|rhs|shs', ('MS Square Tube', 'SS Pipe', 'SS Pipe')),
    (r'\btube\b', ('MS Square Tube', 'SS Tube', 'SS Tube')),
    (r'pipe', ('MS Pipe', 'SS Pipe', 'SS Pipe')),
    (r'round ?bar|roundbar|bright bar|tmt|\brod\b', ('MS Round Bar', 'SS Round Bar', 'SS Round Bar')),
    (r'patti|patta', ('MS Patti', 'SS Patti', 'SS Patti')),
    (r'\bflat\b', ('MS Flat', 'SS Flat', 'SS Flat')),
    (r'angle', ('MS Angle', 'SS Angle', 'SS Angle')),
    (r'channel|ismc', 'MS Channel'),
    (r'beam|\bbim\b|ismb|\bjoist\b', 'MS Beam'),
]
# items the list has no sub-category for: only the main category
MAIN_ONLY = [
    (r'elbow|bend|reducer|\btee\b|\bcap\b|nipple|niple|flange|valve|union|ferrule|socket weld|sorf|\bnb\b|\bsch\b|'
     r'fitting|fiting|plug|bellow|corrug|limpet|sheet metal|casting|\bmesh\b|perforated|square bar|hex bar', 'Raw Material'),
    (r'capacitor|capcitor|board|panel|\bfan\b|bulb|lamp|\bled\b|tube ?light|spreader|saddle|conduit|mcb box|'
     r'starter|vfd|drive|transformer|electrical', 'Electrical Items'),
    (r'pump|gear\b|shaft|spring|roller|wheel|castor|caster|hinge|handle|circlip', 'Mechanical Spares'),
    (r'pad ?lock|lock|hardware|key\b', 'Hardware & Fasteners'),
    (r'\bhose\b|pneumatic|hydraulic', 'Pneumatic & Hydraulic'),
    (r'putty|solution|anabond|loctite|brush', 'Paint & Chemicals'),
]
# the client's old item codes ("ETP 03- ...") say what kind of item it is
PREFIX_MAIN = {
    'ETP': 'Electrical Items', 'MTR': 'Electrical Items',
    'ROD': 'Raw Material', 'MRB': 'Raw Material', 'MF': 'Raw Material', 'SFB': 'Raw Material', 'MA': 'Raw Material',
    'ISMB': 'Raw Material', 'NPP': 'Raw Material', 'PFV': 'Raw Material', 'RED': 'Raw Material', 'SELB': 'Raw Material',
    'SCP': 'Raw Material', 'PLG': 'Raw Material', 'SSP': 'Raw Material', 'MSP': 'Raw Material', 'RHS': 'Raw Material',
    'PLT': 'Raw Material', 'SF': 'Raw Material', 'FHP': 'Raw Material',
    'GBD': 'Cutting & Grinding', 'LBT': 'Paint & Chemicals', 'OPT': 'Paint & Chemicals', 'OTP': 'Paint & Chemicals',
    'WML': 'Welding Consumables', 'SWR': 'Welding Consumables', 'MWR': 'Welding Consumables',
    'LSP': 'Welding Consumables', 'NZ': 'Welding Consumables',
    'BRG': 'Mechanical Spares', 'OSL': 'Mechanical Spares', 'PTP': 'Mechanical Spares', 'VBT': 'Mechanical Spares',
    'GB': 'Mechanical Spares', 'PMP': 'Mechanical Spares',
    'TSL': 'Tools & Safety', 'TLS': 'Tools & Safety',
    'ALN': 'Hardware & Fasteners', 'MSB': 'Hardware & Fasteners', 'HB': 'Hardware & Fasteners', 'HN': 'Hardware & Fasteners',
    'CSW': 'Hardware & Fasteners', 'NYN': 'Hardware & Fasteners', 'FW': 'Hardware & Fasteners', 'DN': 'Hardware & Fasteners',
    'GRB': 'Hardware & Fasteners', 'SAC': 'Hardware & Fasteners', 'HRD': 'Hardware & Fasteners',
    'PKM': 'Packing Material',
}
PREFIX_SUB = {'SWR': 'Welding Rod – SS', 'MWR': 'Welding Rod – MS', 'ARG': 'Gas', 'LPG': 'Gas', 'NTG': 'Gas', 'OXC': 'Gas', 'MTR': 'Motor', 'GB': 'Gearbox', 'VBT': 'Belt',
              'BRG': 'Bearing', 'OSL': 'Seal', 'LSP': 'Welding Accessories', 'NZ': 'Welding Accessories'}
OLD_PREFIX = re.compile(r'^\s*([A-Z]{1,5})\s?\d{0,4}\s*-\s*')


def _by_rules(text, grade):
    for pat, sub in RULES:
        if re.search(pat, text, re.I):
            if isinstance(sub, tuple):
                if grade == 'SS310' and SUBS[norm(sub[1])][2] == 'Raw Material':
                    return 'Raw Material', ''              # SS 310 is not in the list: no sub-category
                sub = sub[2] if grade == 'SS316' else sub[1] if grade in ('SS304', 'SS310') else sub[0]
            if sub == 'Packing Material':
                return 'Packing Material', ''
            hit = SUBS[norm(sub)]
            return hit[2], hit[1]
    for pat, main in MAIN_ONLY:
        if re.search(pat, text, re.I):
            return main, ''
    return None


def classify(name, old_category=''):
    """(main category, sub category, grade guess) for an item; ('', '', grade) when nothing in the list fits.
    Looks at the name, then the old code prefix in the name ("ETP 03- "), then the old category name."""
    name = str(name or '')
    m = OLD_PREFIX.match(name)
    prefix = m.group(1) if m else ''
    bare = name[m.end():] if m else name
    grade = _grade(bare)
    if prefix in PREFIX_SUB:
        s = SUBS[norm(PREFIX_SUB[prefix])]
        return s[2], s[1], grade
    hit = _by_rules(bare, grade)
    if hit:
        return hit + (grade,)
    if prefix in PREFIX_MAIN:
        return PREFIX_MAIN[prefix], '', grade
    old = norm(old_category)
    if old in MAINS:
        return MAINS[old][1], '', grade
    if old in SUBS:
        return SUBS[old][2], SUBS[old][1], grade
    if old and not old.replace('.', '').isdigit():
        grade = grade or _grade(old_category)
        hit = _by_rules(str(old_category), grade)
        if hit:
            return hit + (grade,)
    return '', '', grade


def tree():
    """{main norm: (main name, {sub norm: sub name})} from the item categories, or from CATALOG while none is set up."""
    from .models import ItemCategory
    cats = list(ItemCategory.objects.all())
    mains = {c.id: c for c in cats if not c.parent_id}
    out = {}
    for c in mains.values():
        out[norm(c.name)] = (c.name, {})
    for c in cats:
        if c.parent_id and c.parent_id in mains:
            out[norm(mains[c.parent_id].name)][1][norm(c.name)] = c.name
    if not any(k in MAINS for k in out):
        out = {norm(name): (name, {norm(sub): sub for _, sub, _ in subs}) for _, name, subs in CATALOG}
    return out


def _num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def full_name(name, variant='', size='', grade='', brand='', t=None, l=None, w=None):
    """MS Plate 5mm 2500x1250 IS 2062 (Jindal): each part only when the name does not already say it.
    The item form in the browser (itemName.ts) builds names the same way."""
    out = str(name or '').strip()
    t, l, w = _num(t), _num(l), _num(w)
    parts = [variant, size, f'{t:g}mm' if t else '', f'{l:g}x{w:g}' if l and w else (f'L {l:g}' if l else '')]
    for part in parts + [grade]:
        part = str(part or '').strip()
        if part and norm(part) not in norm(out):
            out = f'{out} {part}'
    brand = str(brand or '').strip()
    if brand and norm(brand) not in norm(out):
        out = f'{out} ({brand})'
    return out[:200]


def kg_per_piece(grade, t, l, w):
    """Weight of one plate / sheet in kg from thickness x length x width in mm (MS 7.85, SS 8.0 g/cm3)."""
    t, l, w = _num(t), _num(l), _num(w)
    if not (t and l and w):
        return 0.0
    density = DENSITY['SS'] if re.search(r'ss|stainless|\b3[01]\dl?\b|\b20[12]\b', str(grade or ''), re.I) else DENSITY['MS']
    return round(t * l * w * density / 1e6, 3)


def next_code(prefix, taken):
    """MS-PLT-001, MS-PLT-002...: the first number free in `taken` (lower-case codes), which it then holds."""
    n = 0
    while True:
        n += 1
        code = f'{prefix}-{n:03d}'
        if code.lower() not in taken:
            taken.add(code.lower())
            return code


def prefix_for(main, sub):
    """Item code prefix: the code of the item's sub-category (or main category) as set up, else the list's."""
    from .models import ItemCategory
    cats = list(ItemCategory.objects.all())
    m = next((c for c in cats if not c.parent_id and norm(c.name) == norm(main)), None) if main else None
    if m and sub:
        s = next((c for c in cats if c.parent_id == m.id and norm(c.name) == norm(sub)), None)
        if s and s.code:
            return s.code
    if sub and norm(sub) in SUBS and (not m or norm(SUBS[norm(sub)][2]) == norm(main)):
        return SUBS[norm(sub)][0]
    if m and m.code:
        return m.code
    if main and norm(main) in MAINS:
        return MAINS[norm(main)][0]
    return 'ITM'


# ------------------------------------------------------------------ category codes: made here, never typed
GRADE_WORDS = {'ms', 'ss', 'gi', 'ci', 'al', 'ss304', 'ss304l', 'ss316', 'ss316l', 'ss310', 'ss202'}
SKIP_WORDS = {'and', 'of', 'the', 'for', 'with'}


def _abbr(word):
    """Plate -> PLT, Sheet -> SHT, Pipe -> PIP: the first letter and the consonants after it, 3 letters."""
    w = re.sub(r'[^A-Z0-9]', '', word.upper())
    if len(w) <= 3:
        return w
    short = (w[0] + re.sub(r'[AEIOU]', '', w[1:]))[:3]
    return short if len(short) == 3 else w[:3]


def code_base(name, parent_code=''):
    """The code a category's name gives, before it is made unique.
    Main: one word -> HRD (Hardware), more words -> their first letters (Raw Material - SS -> RMS).
    Sub: the grade or the main category's code, then the rest (MS Plate -> MS-PLT, Pipe Fittings under HW -> HW-PF)."""
    words = [w for w in re.split(r'[^A-Za-z0-9]+', str(name or '')) if w and w.lower() not in SKIP_WORDS]
    if not parent_code:
        if not words:
            return 'CAT'
        return _abbr(words[0]) if len(words) == 1 else ''.join(w[0] for w in words).upper()[:4]
    grade = next((w.upper() for w in words if w.lower() in GRADE_WORDS), '')
    rest = [w for w in words if w.lower() not in GRADE_WORDS]
    tail = (_abbr(rest[0]) if len(rest) == 1 else ''.join(w[0] for w in rest).upper()[:4]) if rest else 'GEN'
    return f'{grade or parent_code}-{tail}'


def unique_category_code(name, parent_code=''):
    """RMS, then RMS2, RMS3...: free among every category ever made (codes and ids), so a removed one is not reused."""
    from .models import ItemCategory
    taken = set()
    for code, pk in ItemCategory.all_objects.values_list('code', 'id'):
        taken.add(str(code or '').lower())
        taken.add(str(pk or '').lower())
    base = code_base(name, parent_code)[:40]
    code, n = base, 1
    while code.lower() in taken or main_id(code).lower() in taken:
        n += 1
        code = f'{base}{n}'
    return code


def same_category(name, parent_id='', exclude_id=None):
    """The live category with this name in the same place (main, or sub of the same main), if any."""
    from .models import ItemCategory
    q = ItemCategory.objects.filter(parent_id=parent_id or '')
    if exclude_id:
        q = q.exclude(pk=exclude_id)
    return next((c for c in q if norm(c.name) == norm(name)), None)


def item_key(name):
    """Two item names are the same item when they match without case, spaces and punctuation."""
    return norm(name)


def same_item(name, category, sub_category='', exclude_pk=None):
    """The live item with this full name in the same category / sub-category, if any."""
    from .models import ItemMaster
    q = ItemMaster.objects.exclude(status='Inactive')
    if exclude_pk:
        q = q.exclude(pk=exclude_pk)
    key = item_key(name)
    for it in q.only('pk', 'item_code', 'item_name', 'category', 'sub_category'):
        if item_key(it.item_name) == key and norm(it.category) == norm(category) \
                and norm(it.sub_category) == norm(sub_category):
            return it
    return None


def item_code_for(main, sub):
    from .models import ItemMaster
    taken = {c.lower() for c in ItemMaster.all_objects.values_list('item_code', flat=True)}
    return next_code(prefix_for(main, sub), taken)


# ------------------------------------------------------------------ making the categories match the list
def setup(apply=False, move_items=True, remove=True):
    """Report (and with apply, do) what makes the item categories match CATALOG exactly.
    remove=False only adds the missing ones (an item list import does that)."""
    from .models import ItemCategory, ItemMaster
    wanted = {}
    order = 0
    for mcode, main, subs in CATALOG:
        order += 1
        wanted[mcode] = dict(id=main_id(mcode), code=mcode, name=main, parent_id='', options='', sort_order=order * 100,
                             description='Main category')
        for i, (scode, sub, opts) in enumerate(subs, start=1):
            wanted[scode] = dict(id=f'CAT-{scode}', code=scode, name=sub, parent_id=main_id(mcode),
                                 options='\n'.join(opts), sort_order=order * 100 + i, description=f'{main} / {sub}')
    existing = {c.code: c for c in ItemCategory.all_objects.all()}
    make = [k for k in wanted if k not in existing]
    revive = [k for k in wanted if k in existing and (remove or not existing[k].is_active)]
    wanted_ids = {w['id'] for w in wanted.values()}
    remove = [c for k, c in existing.items() if k not in wanted and c.id not in wanted_ids and c.is_active] if remove else []
    moves = []
    if move_items:
        for it in ItemMaster.objects.all():
            main, sub, grade = classify(it.item_name, it.category)
            if placed(it.category, it.sub_category):
                # already in the list (also a choice made by hand): kept; only a missing sub-category is filled in
                if it.sub_category or not sub or norm(main) != norm(it.category):
                    continue
            if (main, sub) != (it.category, it.sub_category) or (grade and not it.material_grade):
                moves.append((it, main, sub, grade))
    report = {'make': len(make), 'keep': len(revive), 'remove': len(remove), 'move': len(moves),
              'noCategory': sum(1 for m in moves if not m[1]),
              'removeNames': sorted(c.name for c in remove)[:40]}
    if not apply:
        return report
    with transaction.atomic():
        for k in make:
            same_id = ItemCategory.all_objects.filter(id=wanted[k]['id']).first()
            if same_id is None:
                ItemCategory.objects.create(**wanted[k])
                continue
            existing[k] = same_id                         # an old category already uses this id: it becomes this one
            revive.append(k)
        for k in revive:
            c = existing[k]
            for f, v in wanted[k].items():
                if f != 'id':
                    setattr(c, f, v)
            c.is_active, c.deleted_at = True, None
            c.save()
        for c in remove:
            c.delete()                                    # soft: it can be brought back from the deleted records
        for it, main, sub, grade in moves:
            it.category, it.sub_category = main, sub
            if grade and not it.material_grade:
                it.material_grade = 'IS 2062' if grade == 'MS' and main == 'Raw Material' else grade
            it.material_grade = it.material_grade[:60]
            it.save(update_fields=['category', 'sub_category', 'material_grade', 'updated_at'])
    return report
