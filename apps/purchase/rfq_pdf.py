"""
Purchase request ("REQUIRE") PDF sent to suppliers by e-mail.

Laid out like Uma Technofab's own printed REQUIRE letter: letterhead with logo, "REQUIRE" title, supplier
address beside the DATE / REQ.NO / BUYER / SHIP TO grid, subject line, item table with blank Rate / Amount
columns for the supplier to fill, terms & conditions and "Thanking you we remain. For, UMA TECHNOFAB."
"""
import io
import re
from html import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.graphics.shapes import Drawing, Line, Polygon
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

from apps.hr.pdf_common import logo as company_logo

# Letterhead exactly as on the company's printed REQUIRE letter.
COMPANY_NAME = 'Uma Technofab'
COMPANY_SIGN_NAME = 'UMA TECHNOFAB.'
COMPANY_ADDRESS_LINES = [
    'Survey No.1040/3 , Village Rajpur ,',
    'Mehsana Highway, Nr.Sandvik Tube Ta.Kadi,',
    'Dist : Mehsana',
]
COMPANY_EMAIL = 'umatechnofab@gmail.com'
COMPANY_GSTIN = '24AAEFU9027H1Z3'
COMPANY_MOBILE = '9925011676'
COMPANY_PHONE = '02764 233976'

DEFAULT_TERMS = [
    'All are required to deliver material strictly along with required /applicable document as '
    '(1) Delivery Challan (2)Commercial invoice (Original +Duplicate) (3)Test &amp; guarantee certificates etc.',
    'Please submit your challan &amp; invoices in duplicate and in English only.',
    'No revision in rate shall be accepted without written confirmation.',
    'No packing, forwarding, delivery charges will be allowed unless specifically authorized by the company in writing.',
    'Material if rejected. It will be your duty to lift the material within one week from the date of rejection (GRN). '
    'We will not be responsible for such rejected material lying within our premises.',
]

# The short default terms the ERP screen used to fill in: these mean "no terms of your own", so the letter's terms are used.
_OLD_SCREEN_DEFAULTS = {
    'Delivery: Material strictly along with Delivery Challan, Tax Invoice & Test Certificate (TC).',
    'Documentation: Please submit your challan & invoices in duplicate and in English only.',
    'Rate Validity: No revision in rate shall be accepted without written confirmation.',
    'Freight & Packaging: No packing, forwarding, delivery charges will be allowed unless authorized in writing.',
    'Rejection: Rejected material must be lifted within one week from the date of rejection (GRN).',
}

BLACK = colors.black
LINE = 0.9


def _txt(value) -> str:
    """Plain text made safe for a reportlab Paragraph, with line breaks kept."""
    return escape(str(value or '').strip()).replace('\r\n', '\n').replace('\n', '<br/>')


def _date(value) -> str:
    """2026-03-11 (or an ISO time) -> 11.03.2026; anything else is shown as given."""
    s = str(value or '').strip()
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2})', s)
    return f'{m.group(3)}.{m.group(2)}.{m.group(1)}' if m else s


def _qty(value) -> str:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return str(value or '').strip()
    return f'{n:g}' if n != int(n) else str(int(n))


def _money(value) -> str:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return ''
    return f'{n:,.2f}' if n > 0 else ''


def _terms(rfq, p):
    """The RFQ's own terms when it has some, otherwise the standard terms of the letter."""
    given = p.get('terms')
    if not isinstance(given, list) or not given:
        raw = str(getattr(rfq, 'terms_and_conditions', None) or p.get('termsAndConditions') or '').strip()
        given = [t.strip() for t in raw.splitlines() if t.strip()] if raw else []
    given = [str(t).strip() for t in given if str(t or '').strip()]
    if not given or set(given) <= _OLD_SCREEN_DEFAULTS:
        return DEFAULT_TERMS
    return [_txt(t) for t in given]


def _styles():
    base = dict(fontName='Times-Bold', textColor=BLACK)
    return {
        'company': ParagraphStyle('Company', fontSize=21, leading=24, **base),
        'addr': ParagraphStyle('Addr', fontSize=10.5, leading=13, **base),
        'addr_plain': ParagraphStyle('AddrPlain', fontName='Times-Roman', fontSize=10.5, leading=13, textColor=BLACK),
        'contact': ParagraphStyle('Contact', fontName='Times-Roman', fontSize=10.5, leading=14, textColor=BLACK, alignment=TA_RIGHT),
        'title': ParagraphStyle('Title', fontSize=13, leading=15, alignment=TA_CENTER, **base),
        'to': ParagraphStyle('To', fontSize=11, leading=14, **base),
        'grid': ParagraphStyle('Grid', fontSize=10.5, leading=13, **base),
        'sub': ParagraphStyle('Sub', fontSize=11, leading=14, **base),
        'th': ParagraphStyle('TH', fontSize=10.5, leading=12.5, alignment=TA_CENTER, **base),
        'cell': ParagraphStyle('Cell', fontSize=10.5, leading=13, **base),
        'cell_c': ParagraphStyle('CellC', fontSize=10.5, leading=13, alignment=TA_CENTER, **base),
        'cell_r': ParagraphStyle('CellR', fontSize=10.5, leading=13, alignment=TA_RIGHT, **base),
        'terms_h': ParagraphStyle('TermsH', fontSize=10.5, leading=13, **base),
        'term': ParagraphStyle('Term', fontName='Times-Roman', fontSize=8.6, leading=10.4, textColor=BLACK,
                               leftIndent=5.5 * mm, firstLineIndent=-5.5 * mm, spaceAfter=0.6),
        'sign': ParagraphStyle('Sign', fontSize=11, leading=15, alignment=TA_CENTER, **base),
    }


def _diamond(size=8):
    """The ❖ bullet of the printed letter, drawn (no font has to carry the sign)."""
    d = Drawing(size, size)
    h = size / 2
    d.add(Polygon([h, 0, size, h, h, size, 0, h], fillColor=BLACK, strokeColor=None))
    d.add(Line(h, 1.3, h, size - 1.3, strokeColor=colors.white, strokeWidth=0.8))
    d.add(Line(1.3, h, size - 1.3, h, strokeColor=colors.white, strokeWidth=0.8))
    d.hAlign = 'CENTER'
    return d


def _items(rfq, p):
    items = getattr(rfq, 'items', None) or p.get('items') or []
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def generate_rfq_pdf(rfq, payload=None) -> bytes:
    """Builds the REQUIRE letter for one RFQ (model object or plain payload) and returns the PDF bytes."""
    p = payload or {}

    def pick(attr, *keys, default=''):
        v = getattr(rfq, attr, None)
        if v in (None, ''):
            for k in keys:
                if p.get(k) not in (None, ''):
                    v = p.get(k)
                    break
        return str(v if v not in (None, '') else default).strip()

    rfq_num = pick('rfq_number', 'rfqNumber', 'rfq_number') or pick('id', 'id', default='')
    rfq_date = _date(pick('rfq_date', 'rfqDate', 'rfq_date'))

    vendor_name = pick('supplier_name', 'supplierName', 'vendorName')
    vendor_mobile = pick('supplier_mobile', 'supplierMobile', 'vendorMobile')
    vendor_addr = pick('supplier_address', 'supplierAddress', 'vendorAddress')
    supps = getattr(rfq, 'suppliers', None) or p.get('suppliers') or []
    s0 = supps[0] if isinstance(supps, list) and supps and isinstance(supps[0], dict) else {}
    if s0:
        vendor_name = vendor_name or s0.get('supplierName') or s0.get('supplier_name') or s0.get('name') or ''
        vendor_mobile = vendor_mobile or s0.get('supplierMobile') or s0.get('supplier_mobile') or s0.get('mobile') or s0.get('phone') or ''
        vendor_addr = vendor_addr or s0.get('supplierAddress') or s0.get('supplier_address') or s0.get('address') or ''
    if not (vendor_name and vendor_addr and vendor_mobile):
        # fill the "TO," block from the supplier master: by the supplier id, else by the e-mail the letter goes to
        try:
            from .models import Supplier
            sup = None
            s_id = pick('supplier_id', 'supplierId', 'supplier_id') or str(s0.get('supplierId') or s0.get('supplier_id') or '')
            if s_id:
                sup = Supplier.objects.filter(id=s_id).first() or Supplier.objects.filter(vendor_code=s_id).first()
            s_mail = pick('supplier_email', 'supplierEmail', 'recipientEmail')
            if sup is None and s_mail and '@' in s_mail:
                found = list(Supplier.objects.filter(email__iexact=s_mail)[:2])
                sup = found[0] if len(found) == 1 else None
            if sup is not None:
                if not vendor_name or vendor_name.lower() in ('supplier', 'vendor'):
                    vendor_name = sup.name or vendor_name
                vendor_mobile = vendor_mobile or sup.mobile or sup.phone or ''
                if not vendor_addr:
                    vendor_addr = ', '.join(x for x in [sup.address, sup.city] if x) if sup.city and sup.city.lower() not in (sup.address or '').lower() else (sup.address or '')
        except Exception:
            pass
    if vendor_name.lower() in ('supplier', 'vendor'):
        vendor_name = ''

    subject = pick('subject', 'subject', default='')
    if not subject or subject.lower() == 'material purchase requirement':
        subject = 'Material Purchase Requirement'
    subject = re.sub(r'^\s*sub\s*:?-?\s*', '', subject, flags=re.I)
    special_note = pick('special_note', 'specialNote')
    buyer = str(p.get('buyer') or 'Uma Techno fab.').strip()
    ship_to = str(p.get('shipTo') or 'LOCAL').strip()
    surcharges = str(p.get('surcharges') or 'NIL').strip()
    taxes = str(p.get('taxes') or 'AS APPLICABLE.').strip()
    delivery = pick('delivery_location', 'deliveryLocation', default='RAJPUR')

    st = _styles()
    page_w = A4[0] - 20 * mm

    def build(page_total: int, fill_to: float | None):
        story = []

        # 1. Letterhead: logo | company name and address | mobile / phone
        logo_img = company_logo(27)
        company = [Paragraph(COMPANY_NAME, st['company'])]
        company += [Paragraph(line, st['addr']) for line in COMPANY_ADDRESS_LINES]
        company += [Paragraph(f'Email:- {COMPANY_EMAIL}', st['addr_plain']),
                    Paragraph(f'G.S.T.NO:{COMPANY_GSTIN}', st['addr_plain'])]
        contact = Paragraph(f'Mobile No.:{COMPANY_MOBILE}<br/>Phone No. :{COMPANY_PHONE}', st['contact'])
        logo_w = 32 * mm if logo_img is not None else 0
        head_cols = ([logo_w] if logo_img is not None else []) + [page_w - logo_w - 58 * mm, 58 * mm]
        head_row = ([logo_img] if logo_img is not None else []) + [company, contact]
        head = Table([head_row], colWidths=head_cols)
        head.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), LINE, BLACK),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('VALIGN', (-1, 0), (-1, 0), 'BOTTOM'),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        story.append(head)

        # 2. "REQUIRE", then the supplier ("TO,") beside the DATE / REQ.NO / ... grid
        to_lines = ['TO,']
        if vendor_name:
            to_lines.append(_txt(vendor_name.upper()) + ('' if vendor_name.endswith('.') else '.'))
        if vendor_addr:
            to_lines.append(_txt(vendor_addr.upper()))
        if vendor_mobile:
            to_lines.append(f'MOB:-{_txt(vendor_mobile)}')
        to_cell = Paragraph('<br/>'.join(to_lines), st['to'])
        left_w = page_w * 0.46
        mid_w = (page_w - left_w) * 0.52
        right_w = page_w - left_w - mid_w
        g = st['grid']
        grid = Table([
            [Paragraph('REQUIRE', st['title']), '', ''],
            [to_cell, Paragraph(f'DATE: {_txt(rfq_date)}', g), Paragraph(f'PAGE NO:1 OF {page_total}', g)],
            ['', Paragraph(f'REQ.NO: {_txt(rfq_num)}', g), Paragraph(f'SURCHARGES:{_txt(surcharges)}', g)],
            ['', Paragraph(f'BUYER: {_txt(buyer)}', g), Paragraph(f'TAXES: {_txt(taxes)}', g)],
            ['', Paragraph(f'SHIP TO: {_txt(ship_to)}', g), Paragraph(f'DELIVERY:{_txt(delivery.upper())}', g)],
            ['', Paragraph(f'G.S.T.NO: {COMPANY_GSTIN}', g), ''],
        ], colWidths=[left_w, mid_w, right_w])
        grid.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), LINE, BLACK),
            ('SPAN', (0, 0), (-1, 0)),
            ('SPAN', (0, 1), (0, -1)),
            ('SPAN', (1, -1), (2, -1)),
            ('LINEBELOW', (1, 0), (-1, -2), LINE, BLACK),
            ('LINEBEFORE', (1, 1), (1, -1), LINE, BLACK),
            ('LINEBEFORE', (2, 1), (2, -2), LINE, BLACK),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 2.5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2.5),
        ]))
        story.append(grid)

        # 3. Subject
        sub = Table([[Paragraph(f'Sub:- {_txt(subject.upper())}', st['sub'])]], colWidths=[page_w])
        sub.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), LINE, BLACK),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        story.append(sub)

        # 4. Items: a ❖ heading for each group, items numbered [1], [2] ... within it, Rate / Amount left blank
        rows = [[Paragraph('Sr.<br/>No.', st['th']), Paragraph('Description of item(s)', st['th']),
                 Paragraph('QTY.', st['th']), Paragraph('Rate .Per<br/>/Kg', st['th']), Paragraph('Amount', st['th'])]]
        group, n = None, 0
        for itm in _items(rfq, p):
            grp = str(itm.get('groupTitle') or itm.get('group_title') or '').strip()
            if grp and grp != group:
                rows.append([_diamond(), Paragraph(f'<u>{_txt(grp.upper())}</u>', st['cell']), '', '', ''])
                n = 0
            group = grp or group
            n += 1
            name = str(itm.get('itemName') or itm.get('item_name') or itm.get('description') or f'Item {n}').strip()
            spec = str(itm.get('dimensions') or itm.get('specification') or '').strip()
            if spec and spec.lower() in name.lower():
                spec = ''
            desc = _txt(name.upper())
            if spec:
                desc += '<br/>' + _txt(spec.upper())
            qty = _qty(itm.get('quantity') or itm.get('requiredQuantity') or itm.get('required_quantity'))
            uom = str(itm.get('unitOfMeasure') or itm.get('unit_of_measure') or itm.get('unit') or 'KG').strip().upper()
            rows.append([
                Paragraph(f'[{n}]', st['cell_c']),
                Paragraph(desc, st['cell']),
                Paragraph(f'{qty} {_txt(uom)}'.strip(), st['cell_c']),
                Paragraph(_money(itm.get('rate')), st['cell_r']),
                Paragraph(_money(itm.get('amount')), st['cell_r']),
            ])
        if special_note:
            rows.append(['', Paragraph(_txt(special_note.upper()), st['cell']), '', '', ''])
        widths = [17 * mm, page_w - 17 * mm - 3 * 28 * mm, 28 * mm, 28 * mm, 28 * mm]
        style = [
            ('BOX', (0, 0), (-1, -1), LINE, BLACK),
            ('LINEBELOW', (0, 0), (-1, 0), LINE, BLACK),
            ('LINEAFTER', (0, 0), (-2, -1), LINE, BLACK),
            ('VALIGN', (0, 0), (-1, 0), 'MIDDLE'),
            ('VALIGN', (0, 1), (-1, -1), 'TOP'),
            ('ALIGN', (0, 1), (0, -1), 'CENTER'),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 1), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 3),
        ]
        items_table = Table(rows, colWidths=widths, repeatRows=1)
        items_table.setStyle(TableStyle(style))
        if fill_to:
            # stretch the item table so the letter fills the page like the printed one
            _w, h = items_table.wrap(page_w, A4[1])
            if h < fill_to:
                rows.append(['', '', '', '', ''])
                items_table = Table(rows, colWidths=widths, repeatRows=1,
                                    rowHeights=[None] * (len(rows) - 1) + [fill_to - h])
                items_table.setStyle(TableStyle(style))
        story.append(items_table)

        # 5. Terms & conditions | thanking you
        terms = [Paragraph('<u>TERMS &amp; CONDITIONS</u>', st['terms_h'])]
        terms += [Paragraph(f'({i})&nbsp;&nbsp;{t}', st['term']) for i, t in enumerate(_terms(rfq, p), 1)]
        sign = Paragraph(f'Thanking you we remain.<br/>For,<br/>{COMPANY_SIGN_NAME}', st['sign'])
        foot = Table([[terms, sign]], colWidths=[page_w * 0.66, page_w * 0.34])
        foot.setStyle(TableStyle([
            ('BOX', (0, 0), (-1, -1), LINE, BLACK),
            ('LINEAFTER', (0, 0), (0, 0), LINE, BLACK),
            ('VALIGN', (0, 0), (0, 0), 'TOP'),
            ('VALIGN', (1, 0), (1, 0), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        story.append(foot)
        return story

    def render(page_total, fill_to=None):
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=10 * mm - 6, rightMargin=10 * mm - 6,
                                topMargin=10 * mm - 6, bottomMargin=10 * mm - 6,
                                title=f'REQUIRE {rfq_num}', author=COMPANY_NAME)
        story = build(page_total, fill_to)
        doc.build(list(story))   # build() empties the list it is given: keep ours for measuring
        return buf.getvalue(), doc.page, story

    # First pass: how many pages, and how much room is left on a one-page letter.
    frame_h = A4[1] - 20 * mm   # margins are set so the frame (6pt padding) leaves 10 mm on every side
    pdf, pages, story = render(1)
    if pages == 1:
        used = sum(f.wrap(page_w, A4[1])[1] for f in story)
        spare = frame_h - used - 2 * mm
        if spare > 5 * mm:
            items_h = story[3].wrap(page_w, A4[1])[1]
            pdf, pages2, _ = render(1, fill_to=items_h + spare)
            if pages2 != 1:   # never let the stretch push the letter onto a second page
                pdf, _, _ = render(1)
        return pdf
    pdf, _, _ = render(pages)
    return pdf
