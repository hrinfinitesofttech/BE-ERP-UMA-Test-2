"""
Free GST / tax tools that need no paid API:
  * GSTIN and PAN checks done offline (format, state code, check character) - the same test the GST portal applies first;
  * the files the government portals accept: GSTR-1, GSTR-3B, e-invoice (NIC schema 1.1) and e-way bill bulk JSON;
  * a readiness check that lists what is missing in an invoice BEFORE it is uploaded.
A paid GSP only automates the upload; it uses exactly these payloads (see integration_providers.py).
"""
import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from apps.core.keys import both_cases

CHARS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'
GSTIN_RE = re.compile(r'^[0-3][0-9][A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$')
PAN_RE = re.compile(r'^[A-Z]{5}[0-9]{4}[A-Z]$')

STATES = {
    '01': 'Jammu & Kashmir', '02': 'Himachal Pradesh', '03': 'Punjab', '04': 'Chandigarh', '05': 'Uttarakhand', '06': 'Haryana', '07': 'Delhi',
    '08': 'Rajasthan', '09': 'Uttar Pradesh', '10': 'Bihar', '11': 'Sikkim', '12': 'Arunachal Pradesh', '13': 'Nagaland', '14': 'Manipur',
    '15': 'Mizoram', '16': 'Tripura', '17': 'Meghalaya', '18': 'Assam', '19': 'West Bengal', '20': 'Jharkhand', '21': 'Odisha', '22': 'Chhattisgarh',
    '23': 'Madhya Pradesh', '24': 'Gujarat', '26': 'Dadra & Nagar Haveli and Daman & Diu', '27': 'Maharashtra', '28': 'Andhra Pradesh (old)',
    '29': 'Karnataka', '30': 'Goa', '31': 'Lakshadweep', '32': 'Kerala', '33': 'Tamil Nadu', '34': 'Puducherry', '35': 'Andaman & Nicobar',
    '36': 'Telangana', '37': 'Andhra Pradesh', '38': 'Ladakh', '97': 'Other Territory', '99': 'Centre Jurisdiction',
}
PAN_TYPES = {'P': 'Individual', 'C': 'Company', 'H': 'HUF', 'F': 'Firm / LLP', 'A': 'Association of Persons', 'T': 'Trust', 'B': 'Body of Individuals',
             'L': 'Local Authority', 'J': 'Artificial Juridical Person', 'G': 'Government'}
UQC = {'NOS': 'NOS', 'NO': 'NOS', 'NOS.': 'NOS', 'PCS': 'PCS', 'PC': 'PCS', 'PIECE': 'PCS', 'KG': 'KGS', 'KGS': 'KGS', 'KILOGRAM': 'KGS', 'MTR': 'MTR', 'M': 'MTR',
       'METER': 'MTR', 'MT': 'MTS', 'TON': 'MTS', 'TONNE': 'MTS', 'LTR': 'LTR', 'L': 'LTR', 'SET': 'SET', 'SETS': 'SET', 'UNIT': 'UNT', 'UNITS': 'UNT',
       'BOX': 'BOX', 'PAIR': 'PRS', 'ROLL': 'ROL', 'SQM': 'SQM', 'SQF': 'SQF', 'JOB': 'OTH', 'LOT': 'OTH', 'OTH': 'OTH'}


def dec(v):
    try:
        return Decimal(str(v or 0))
    except Exception:
        return Decimal('0')


def q2(v):
    return float(dec(v).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


# ======================================================================================= GSTIN / PAN
def gstin_check_char(first14):
    total = 0
    for i, ch in enumerate(first14):
        v = CHARS.index(ch) * (1 if i % 2 == 0 else 2)
        total += v // 36 + v % 36
    return CHARS[(36 - total % 36) % 36]


def validate_gstin(g):
    """Offline test: 15 characters, state code, PAN inside, 14th = Z and the check character. It cannot say whether the
    GSTIN is ACTIVE - for that use the free 'Search Taxpayer' on the GST portal."""
    g = (g or '').strip().upper()
    out = {'gstin': g, 'valid': False, 'reason': '', 'stateCode': g[:2], 'state': STATES.get(g[:2], ''), 'pan': g[2:12] if len(g) >= 12 else '', 'panType': ''}
    if len(g) != 15:
        out['reason'] = 'A GSTIN has exactly 15 characters.'
    elif not GSTIN_RE.match(g):
        out['reason'] = 'The format is wrong (2 digit state, 10 character PAN, entity number, Z, check character).'
    elif g[:2] not in STATES:
        out['reason'] = f'State code {g[:2]} does not exist.'
    elif gstin_check_char(g[:14]) != g[14]:
        out['reason'] = f'The check character should be {gstin_check_char(g[:14])}: a digit is probably mistyped.'
    else:
        out['valid'] = True
        out['panType'] = PAN_TYPES.get(g[5], '')
    if out['valid'] is False and out['pan'] and PAN_RE.match(out['pan']):
        out['panType'] = PAN_TYPES.get(out['pan'][3], '')
    return out


def validate_pan(p):
    p = (p or '').strip().upper()
    out = {'pan': p, 'valid': False, 'reason': '', 'type': ''}
    if len(p) != 10 or not PAN_RE.match(p):
        out['reason'] = 'A PAN is 5 letters, 4 digits and 1 letter (e.g. ABCPM1234A).'
    elif p[3] not in PAN_TYPES:
        out['reason'] = f'The 4th letter "{p[3]}" is not a valid PAN holder type.'
    else:
        out['valid'] = True
        out['type'] = PAN_TYPES[p[3]]
        out['isCompany'] = p[3] in 'CFT'
    return out


# ======================================================================================= parties
def company():
    """Seller details: the Company profile, with the GSTIN / PAN set in Accounting policy taking priority."""
    from apps.core.models import CompanySetting
    from .finance_models import AccountingPolicy
    c = CompanySetting.objects.first()
    pol = AccountingPolicy.load()
    gstin = (pol.company_gstin or (c.gstin if c else '') or '').strip().upper()
    state_code = gstin[:2] if len(gstin) >= 2 else (pol.state_code or '24')
    return {
        'name': getattr(c, 'company_name', ''),
        'gstin': gstin,
        'pan': pol.company_pan or getattr(c, 'pan', ''),
        'cin': getattr(c, 'cin', ''),
        'address': getattr(c, 'address', ''),
        'city': getattr(c, 'city', ''),
        'pincode': getattr(c, 'pincode', ''),
        'state': getattr(c, 'state', '') or STATES.get(state_code, ''),
        'country': getattr(c, 'country', 'India'),
        'email': getattr(c, 'email', ''),
        'phone': getattr(c, 'phone', ''),
        'stateCode': state_code,
        'bankName': getattr(c, 'bank_name', ''),
        'bankAccountNo': getattr(c, 'bank_account_no', ''),
        'bankIfsc': getattr(c, 'bank_ifsc', ''),
        'bankBranch': getattr(c, 'bank_branch', ''),
    }


def buyer_of(inv):
    from apps.crm.models import Customer
    cust = Customer.objects.filter(id=inv.customer_id).first() or Customer.objects.filter(company_name=inv.customer_name).first()
    gstin = (inv.customer_gstin or getattr(cust, 'gstin', '') or '').strip().upper()
    return {'name': inv.customer_name, 'gstin': gstin, 'address': inv.billing_address or getattr(cust, 'billing_address', '') or '',
            'shipping': inv.shipping_address or getattr(cust, 'shipping_address', '') or '', 'city': getattr(cust, 'city', ''), 'state': getattr(cust, 'state', ''),
            'pincode': getattr(cust, 'pincode', ''), 'stateCode': gstin[:2] if len(gstin) >= 2 else ''}


DOC_NO_RE = re.compile(r'^[A-Za-z1-9][A-Za-z0-9/-]{0,15}$')


def clean_text(v, limit=100):
    """The portal refuses a double quote or a backslash in names and addresses."""
    return re.sub(r'[\\"]', '', str(v or '')).strip()[:limit]


def _clean_pin(p):
    d = re.sub(r'\D', '', str(p or ''))
    return int(d[:6]) if len(d) >= 6 else None


def _dmy(d):
    return d.strftime('%d/%m/%Y') if d else ''


# ======================================================================================= invoice lines
def invoice_lines(inv, intra):
    """Items of the invoice with the tax split worked out per line (the portals check the totals add up)."""
    items = both_cases(inv.items if isinstance(inv.items, list) else [])
    lines = []
    for n, it in enumerate(items, 1):
        qty = dec(it.get('quantity') or 1)
        rate = dec(it.get('unitPrice') or it.get('rate') or 0)
        gross = qty * rate
        disc = dec(it.get('discount') or 0)
        taxable = gross - disc
        gst = dec(it.get('taxRate') or it.get('gstRate') or it.get('gstPercentage') or 18)
        tax = (taxable * gst / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        half = (tax / 2).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        hsn = re.sub(r'\D', '', str(it.get('hsnSac') or it.get('hsnCode') or it.get('hsn') or ''))
        unit = str(it.get('unit') or it.get('uom') or 'NOS').strip().upper()
        lines.append({'n': n, 'desc': (it.get('description') or it.get('productName') or it.get('itemName') or f'Item {n}')[:300], 'hsn': hsn, 'qty': qty, 'unit': UQC.get(unit, 'OTH'),
                      'rate': rate, 'gross': gross, 'discount': disc, 'taxable': taxable, 'gstRate': gst, 'cgst': half if intra else Decimal('0'),
                      'sgst': (tax - half) if intra else Decimal('0'), 'igst': Decimal('0') if intra else tax, 'total': taxable + tax,
                      'isService': hsn.startswith('99')})
    return lines


def is_intra(inv, seller_state, buyer_state):
    if dec(inv.igst_amount or inv.igst_total) > 0:
        return False
    if buyer_state and seller_state:
        return buyer_state == seller_state
    return True       # unknown buyer state: treat as the same state (CGST + SGST)


# ======================================================================================= readiness
def readiness(inv, kind='einvoice'):
    """What is missing before the invoice can be uploaded. Returns a list of plain-language problems."""
    s, b = company(), buyer_of(inv)
    probs = []
    sv = validate_gstin(s['gstin'])
    if not s['gstin']:
        probs.append('Company GSTIN is not set (Accounting → Audit & Closing → Policy, or Company profile).')
    elif not sv['valid']:
        probs.append(f'Company GSTIN {s["gstin"]} looks wrong: {sv["reason"]}')
    for k, label in (('address', 'Company address'), ('city', 'Company city'), ('pincode', 'Company pincode')):
        if not s[k]:
            probs.append(f'{label} is missing in the Company profile.')
    if _clean_pin(s['pincode']) is None:
        probs.append('Company pincode must be 6 digits.')
    if not DOC_NO_RE.match(inv.invoice_number or ''):
        probs.append(f'Invoice number "{inv.invoice_number}" is not accepted by the portal: up to 16 characters, letters / digits / "/" / "-" only, and it must not start with 0, "/" or "-".')
    if inv.invoice_date and inv.invoice_date < date(2025, 4, 1):
        probs.append('The portal does not accept documents dated before 01-04-2025.')
    if len((s['name'] or '').strip()) < 3:
        probs.append('Company name must be at least 3 characters.')
    if len((s['city'] or '').strip()) < 3:
        probs.append('Company city (place) must be at least 3 characters.')
    if kind == 'einvoice':
        if len((b['name'] or '').strip()) < 3:
            probs.append('Customer name must be at least 3 characters.')
        if b['gstin'] and len((b['city'] or '').strip()) < 3:
            probs.append('Customer city / place (at least 3 letters) is missing in the customer master.')
        if not b['gstin']:
            probs.append('Customer has no GSTIN: e-invoice is for registered (B2B) customers only; this invoice does not need an IRN.')
        else:
            bv = validate_gstin(b['gstin'])
            if not bv['valid']:
                probs.append(f'Customer GSTIN {b["gstin"]} looks wrong: {bv["reason"]}')
        if not b['address']:
            probs.append('Customer billing address is missing.')
        if _clean_pin(b['pincode']) is None:
            probs.append('Customer pincode (6 digits) is missing in the customer master.')
    intra = is_intra(inv, s['stateCode'], b['stateCode'])
    lines = invoice_lines(inv, intra)
    if not lines:
        probs.append('The invoice has no item lines.')
    for l in lines:
        if not l['hsn']:
            probs.append(f'Line {l["n"]}: HSN / SAC code is missing.')
        elif len(l['hsn']) not in (4, 6, 8):
            probs.append(f'Line {l["n"]}: HSN / SAC "{l["hsn"]}" must have 4, 6 or 8 digits.')
        if l['rate'] <= 0:
            probs.append(f'Line {l["n"]}: unit price is zero.')
    taxable = sum((l['taxable'] for l in lines), Decimal('0'))
    inv_taxable = dec(inv.taxable_amount or inv.subtotal)
    rnd = dec(inv.grand_total) - (taxable + sum((l['cgst'] + l['sgst'] + l['igst'] for l in lines), Decimal('0')))
    if lines and abs(rnd) > Decimal('99.99'):
        probs.append(f'The invoice total differs from the sum of its lines by {q2(rnd)}; the portal allows a round-off of at most 99.99.')
    if lines and abs(taxable - inv_taxable) > Decimal('1'):
        probs.append(f'Item lines add up to {q2(taxable)} but the invoice taxable value is {q2(inv_taxable)}.')
    tax = sum((l['cgst'] + l['sgst'] + l['igst'] for l in lines), Decimal('0'))
    inv_tax = dec(inv.cgst_amount or inv.cgst_total) + dec(inv.sgst_amount or inv.sgst_total) + dec(inv.igst_amount or inv.igst_total)
    if lines and abs(tax - inv_tax) > Decimal('1'):
        probs.append(f'Tax on the lines is {q2(tax)} but the invoice shows {q2(inv_tax)}.')
    if (inv.status or '').lower() in ('draft', 'cancelled', 'canceled', 'rejected'):
        probs.append(f'Invoice status is {inv.status}: approve it first.')
    return probs


# ======================================================================================= e-invoice (NIC schema 1.1)
def einvoice_payload(inv):
    s, b = company(), buyer_of(inv)
    intra = is_intra(inv, s['stateCode'], b['stateCode'])
    lines = invoice_lines(inv, intra)
    items = [{'SlNo': str(l['n']), 'PrdDesc': clean_text(l['desc'], 300), 'IsServc': 'Y' if l['isService'] else 'N', 'HsnCd': l['hsn'], 'Qty': q2(l['qty']), 'Unit': l['unit'],
              'UnitPrice': q2(l['rate']), 'TotAmt': q2(l['gross']), 'Discount': q2(l['discount']), 'AssAmt': q2(l['taxable']), 'GstRt': q2(l['gstRate']),
              'IgstAmt': q2(l['igst']), 'CgstAmt': q2(l['cgst']), 'SgstAmt': q2(l['sgst']), 'TotItemVal': q2(l['total'])} for l in lines]
    sums = lambda k: q2(sum((l[k] for l in lines), Decimal('0')))
    ass, cg, sg, ig = sums('taxable'), sums('cgst'), sums('sgst'), sums('igst')
    tot = q2(dec(ass) + dec(cg) + dec(sg) + dec(ig))
    grand = q2(inv.grand_total)
    return {
        'Version': '1.1',
        'TranDtls': {'TaxSch': 'GST', 'SupTyp': 'B2B', 'RegRev': 'N', 'IgstOnIntra': 'N'},
        'DocDtls': {'Typ': 'INV', 'No': inv.invoice_number, 'Dt': inv.invoice_date.strftime('%d/%m/%Y')},
        'SellerDtls': {'Gstin': s['gstin'], 'LglNm': clean_text(s['name']), 'Addr1': clean_text(s['address']), 'Loc': clean_text(s['city'], 50), 'Pin': _clean_pin(s['pincode']), 'Stcd': s['stateCode']},
        'BuyerDtls': {'Gstin': b['gstin'], 'LglNm': clean_text(b['name']), 'Pos': b['stateCode'], 'Addr1': clean_text(b['address']), 'Loc': clean_text(b['city']), 'Pin': _clean_pin(b['pincode']),
                      'Stcd': b['stateCode']},
        'ItemList': items,
        'ValDtls': {'AssVal': ass, 'CgstVal': cg, 'SgstVal': sg, 'IgstVal': ig, 'RndOffAmt': q2(dec(grand) - dec(tot)), 'TotInvVal': grand},
    }


# ======================================================================================= e-way bill (bulk upload JSON)
def eway_item(l, intra):
    return {'productName': l['desc'][:100], 'productDesc': l['desc'][:100], 'hsnCode': int(l['hsn'][:8]) if l['hsn'] else 0, 'quantity': q2(l['qty']), 'qtyUnit': l['unit'],
            'taxableAmount': q2(l['taxable']), 'sgstRate': q2(l['gstRate'] / 2) if intra else 0, 'cgstRate': q2(l['gstRate'] / 2) if intra else 0,
            'igstRate': 0 if intra else q2(l['gstRate']), 'cessRate': 0}


def eway_payload(inv, transport=None):
    """One bill of the portal's bulk-upload JSON. transport = {mode, distanceKm, transporterId, transporterName, docNo, docDate, vehicleNo}"""
    t = transport or {}
    s, b = company(), buyer_of(inv)
    intra = is_intra(inv, s['stateCode'], b['stateCode'])
    lines = invoice_lines(inv, intra)
    sums = lambda k: q2(sum((l[k] for l in lines), Decimal('0')))
    taxable = sums('taxable')
    to_pin = _clean_pin(b['pincode']) or 0
    bill = {
        'userGstin': s['gstin'], 'supplyType': 'O', 'subSupplyType': 1, 'docType': 'INV', 'docNo': inv.invoice_number, 'docDate': _dmy(inv.invoice_date),
        'transType': 1, 'fromGstin': s['gstin'], 'fromTrdName': s['name'], 'fromAddr1': s['address'][:100], 'fromPlace': s['city'], 'fromPincode': _clean_pin(s['pincode']),
        'fromStateCode': int(s['stateCode'] or 0), 'actFromStateCode': int(s['stateCode'] or 0),
        'toGstin': b['gstin'] or 'URP', 'toTrdName': b['name'], 'toAddr1': (b['shipping'] or b['address'])[:100], 'toPlace': b['city'], 'toPincode': to_pin,
        'toStateCode': int(b['stateCode'] or 0), 'actToStateCode': int(b['stateCode'] or 0),
        'totalValue': taxable, 'cgstValue': sums('cgst'), 'sgstValue': sums('sgst'), 'igstValue': sums('igst'), 'cessValue': 0,
        'totInvValue': q2(inv.grand_total), 'transMode': str(t.get('mode', '1')), 'transDistance': str(t.get('distanceKm', '0')),
        'transporterId': t.get('transporterId', ''), 'transporterName': t.get('transporterName', ''), 'transDocNo': t.get('docNo', ''),
        'transDocDate': t.get('docDate', ''), 'vehicleNo': (t.get('vehicleNo', '') or '').replace(' ', '').upper(), 'vehicleType': 'R',
        'itemList': [eway_item(l, intra) for l in lines],
    }
    return bill


def eway_problems(inv, transport=None):
    t = transport or {}
    probs = readiness(inv, kind='eway')
    if not (t.get('vehicleNo') or t.get('transporterId')):
        probs.append('Vehicle number or Transporter ID is needed (one of the two).')
    if not t.get('distanceKm'):
        probs.append('Distance in km is needed (the portal can also fill it from the pincodes).')
    b = buyer_of(inv)
    if _clean_pin(b['pincode']) is None:
        probs.append('Delivery pincode (customer master) is missing.')
    return probs


# ======================================================================================= return files in the portal format
def _period_parts(period):
    return period[5:7] + period[:4]     # MMYYYY


def gstr1_portal_json(period, rows):
    """GSTR-1 (b2b, b2cs, hsn) in the structure of the GST offline utility. `rows` are Sales invoices of the month."""
    s = company()
    b2b, b2cs, hsn = {}, {}, {}
    for inv in rows:
        b = buyer_of(inv)
        intra = is_intra(inv, s['stateCode'], b['stateCode'])
        lines = invoice_lines(inv, intra)
        pos = (b['stateCode'] or s['stateCode'])
        if b['gstin']:
            entry = {'inum': inv.invoice_number, 'idt': inv.invoice_date.strftime('%d-%m-%Y'), 'val': q2(inv.grand_total), 'pos': pos, 'rchrg': 'N', 'inv_typ': 'R', 'itms': []}
            rates = {}
            for l in lines:
                r = rates.setdefault(q2(l['gstRate']), {'txval': Decimal('0'), 'iamt': Decimal('0'), 'camt': Decimal('0'), 'samt': Decimal('0')})
                r['txval'] += l['taxable']; r['iamt'] += l['igst']; r['camt'] += l['cgst']; r['samt'] += l['sgst']
            for n, (rt, v) in enumerate(sorted(rates.items()), 1):
                entry['itms'].append({'num': n, 'itm_det': {'txval': q2(v['txval']), 'rt': rt, 'iamt': q2(v['iamt']), 'camt': q2(v['camt']), 'samt': q2(v['samt']), 'csamt': 0}})
            b2b.setdefault(b['gstin'], []).append(entry)
        else:
            for l in lines:
                k = (pos, q2(l['gstRate']), 'INTRA' if intra else 'INTER')
                v = b2cs.setdefault(k, {'txval': Decimal('0'), 'iamt': Decimal('0'), 'camt': Decimal('0'), 'samt': Decimal('0')})
                v['txval'] += l['taxable']; v['iamt'] += l['igst']; v['camt'] += l['cgst']; v['samt'] += l['sgst']
        for l in lines:
            h = hsn.setdefault((l['hsn'] or 'NA', l['unit'], q2(l['gstRate'])), {'qty': Decimal('0'), 'val': Decimal('0'), 'txval': Decimal('0'), 'iamt': Decimal('0'), 'camt': Decimal('0'), 'samt': Decimal('0'), 'desc': l['desc'][:30]})
            h['qty'] += l['qty']; h['val'] += l['total']; h['txval'] += l['taxable']; h['iamt'] += l['igst']; h['camt'] += l['cgst']; h['samt'] += l['sgst']
    return {
        'gstin': s['gstin'], 'fp': _period_parts(period), 'version': 'GST3.1.6', 'hash': 'hash',
        'b2b': [{'ctin': ctin, 'inv': invs} for ctin, invs in b2b.items()],
        'b2cs': [{'sply_ty': t, 'rt': rt, 'typ': 'OE', 'pos': pos, 'txval': q2(v['txval']), 'iamt': q2(v['iamt']), 'camt': q2(v['camt']), 'samt': q2(v['samt']), 'csamt': 0}
                 for (pos, rt, t), v in b2cs.items()],
        'hsn': {'data': [{'num': i, 'hsn_sc': k[0], 'desc': v['desc'], 'uqc': k[1], 'qty': q2(v['qty']), 'val': q2(v['val']), 'txval': q2(v['txval']), 'iamt': q2(v['iamt']),
                          'camt': q2(v['camt']), 'samt': q2(v['samt']), 'csamt': 0, 'rt': k[2]} for i, (k, v) in enumerate(hsn.items(), 1)]},
        'note': 'Prepared by the ERP from the ledger. Have your CA check it, then upload with the GST offline tool / portal.',
    }


def gstr3b_portal_json(period, summary):
    s = company()
    o, i = summary['outputGst'], summary['inputGst']
    return {
        'gstin': s['gstin'], 'ret_period': _period_parts(period),
        'sup_details': {'osup_det': {'txval': o['taxable'], 'iamt': o['igst'], 'camt': o['cgst'], 'samt': o['sgst'], 'csamt': 0}},
        'itc_elg': {'itc_avl': [{'ty': 'OTH', 'iamt': i['igst'], 'camt': i['cgst'], 'samt': i['sgst'], 'csamt': 0}],
                    'itc_rev': [{'ty': 'RUL', 'iamt': 0, 'camt': 0, 'samt': 0, 'csamt': 0}],
                    'itc_net': {'iamt': i['igst'], 'camt': i['cgst'], 'samt': i['sgst'], 'csamt': 0}},
        'tax_payment_hint': summary['ledgerPosition'],
        'note': 'Prepared by the ERP from the ledger. Have your CA check it before filing.',
    }
