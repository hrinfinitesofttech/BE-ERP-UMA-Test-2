import io
import json
import os
import re
from xml.sax.saxutils import escape as _xml_escape
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    KeepTogether,
    HRFlowable,
    Flowable,
    Image,
)
from reportlab.lib.utils import ImageReader
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_RIGHT, TA_CENTER, TA_JUSTIFY


LOGO_PATH = os.path.join(os.path.dirname(__file__), '..', '..', 'static', 'uma-logo.png')


def logo_flowable(width):
    """The colour company logo, or an empty cell if the file cannot be read."""
    try:
        img_w, img_h = ImageReader(LOGO_PATH).getSize()
        return Image(LOGO_PATH, width=width, height=width * img_h / img_w, mask='auto')
    except Exception:
        return ''


class BottomAnchored(Flowable):
    """Places a block at the very bottom of the page, moving to a new page if it does not fit."""
    def __init__(self, block):
        super().__init__()
        self.block = block

    def wrap(self, avail_width, avail_height):
        block_width, block_height = self.block.wrap(avail_width, avail_height)
        self.offset_x = (avail_width - block_width) / 2
        self.width = avail_width
        self.height = avail_height - 0.01 if block_height <= avail_height else block_height
        return self.width, self.height

    def split(self, avail_width, avail_height):
        return []

    def draw(self):
        self.block.drawOn(self.canv, self.offset_x, 0)


class NumberedCanvas(canvas.Canvas):
    """
    Two-pass canvas that computes and renders the total page count
    and a professional footer with company credentials and confidentiality note.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_number(num_pages)
            super().showPage()
        super().save()

    def draw_page_number(self, page_count):
        self.saveState()
        self.setFont('Helvetica', 8)
        self.setFillColor(colors.HexColor('#70665F'))
        self.setStrokeColor(colors.HexColor('#EBE3DB'))
        self.setLineWidth(0.6)

        # Footer divider line
        margin_x = 14 * mm
        self.line(margin_x, 14 * mm, A4[0] - margin_x, 14 * mm)

        # Left footnote
        self.drawString(
            margin_x,
            9 * mm,
            'UMA TECHNO FAB PVT. LTD. • Commercial Proposal • Confidential'
        )

        # Right page numbering
        page_text = f'Page {self._pageNumber} of {page_count}'
        self.drawRightString(A4[0] - margin_x, 9 * mm, page_text)
        self.restoreState()


def _rupee_prefix():
    """The built-in PDF fonts have no rupee sign, so borrow it from a system font when there is one."""
    for path in ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 'C:/Windows/Fonts/arial.ttf',
                 '/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf'):
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont('Rupee', path))
                return '<font name="Rupee">\u20b9</font>'
            except Exception:
                continue
    return 'Rs. '


RUPEE = _rupee_prefix()


def format_inr(val):
    """Same as the screen: rupee sign, Indian grouping (1,50,000), no paise."""
    try:
        number = int(Decimal(str(val or 0)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (ValueError, TypeError, ArithmeticError):
        number = 0
    digits, sign = str(abs(number)), '-' if number < 0 else ''
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}{RUPEE}{','.join(groups + [tail])}"


def format_day(value):
    """2026-12-07 -> 07 Dec 2026, like the screen. Anything else is left as it is."""
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').strftime('%d %b %Y')
    except ValueError:
        return value


def format_qty(value):
    try:
        return f"{float(value):g}"
    except (ValueError, TypeError):
        return value


def generate_quotation_pdf(quotation, active_revision=None, payload=None) -> bytes:
    """
    Generate an official, branded Quotation PDF matching the ERP's printable layout.
    Accepts Quotation model instances or dictionary/SimpleNamespace data structures.
    """
    payload = payload or {}

    # Extract base attributes
    quotation_number = str(getattr(quotation, 'quotation_number', None) or payload.get('quotationNumber') or 'QT-DRAFT').strip()
    cur_rev_num = str(getattr(quotation, 'current_revision', None) or payload.get('currentRevision') or 'Rev-00').strip()
    date_str = str(getattr(quotation, 'date', None) or payload.get('date') or '').strip()
    valid_until = str(getattr(quotation, 'valid_until', None) or payload.get('validUntil') or '30 Days from date').strip()
    customer_name = str(getattr(quotation, 'customer_name', None) or payload.get('customerName') or 'Valued Customer').strip()
    contact_person = str(getattr(quotation, 'contact_person', None) or payload.get('contactPerson') or customer_name).strip()
    contact_email = str(getattr(quotation, 'contact_email', None) or payload.get('contactEmail') or payload.get('recipientEmail') or '').strip()
    contact_mobile = str(getattr(quotation, 'contact_mobile', None) or payload.get('contactMobile') or '').strip()
    machine_product = str(getattr(quotation, 'machine_product', None) or payload.get('machineProduct') or 'Industrial Fabrication Equipment').strip()
    enquiry_id = str(getattr(quotation, 'enquiry_id', None) or payload.get('enquiryId') or '').strip()

    # Resolve customer address, city, state, pincode and GSTIN from linked Customer / Lead
    cust_address = str(payload.get('customerAddress') or payload.get('billingAddress') or '').strip()
    cust_city = str(payload.get('city') or '').strip()
    cust_state = str(payload.get('state') or '').strip()
    cust_pincode = str(payload.get('pincode') or '').strip()
    cust_gstin = str(payload.get('gstin') or payload.get('customerGstin') or '').strip()
    try:
        from apps.crm.models import Customer as _Cust, Lead as _Lead
        cid = str(getattr(quotation, 'customer_id', None) or payload.get('customerId') or '').strip()
        lid = str(getattr(quotation, 'lead_id', None) or payload.get('leadId') or '').strip()
        _lead = _Lead.objects.filter(id=lid).first() if lid else None
        if not _lead and lid:
            _lead = _Lead.objects.filter(lead_no=lid).first()
        _cust = _Cust.objects.filter(id=cid).first() if cid else None
        # Use ONE cohesive address source (Lead or Customer) so fields from two records are never mixed
        lead_has_addr = bool(_lead and any(str(x or '').strip() for x in (_lead.address, _lead.city, _lead.state, _lead.pincode)))
        if not _cust and not lead_has_addr and customer_name:
            _cust = _Cust.objects.filter(company_name__iexact=customer_name).first()
        cust_has_addr = bool(_cust and any(str(x or '').strip() for x in (_cust.billing_address, _cust.shipping_address, _cust.city, _cust.state, _cust.pincode)))
        if not any((cust_address, cust_city, cust_state, cust_pincode)):
            if lead_has_addr:
                cust_address = str(_lead.address or '').strip()
                cust_city = str(_lead.city or '').strip()
                cust_state = str(_lead.state or '').strip()
                cust_pincode = str(_lead.pincode or '').strip()
            elif cust_has_addr:
                cust_address = str(_cust.billing_address or _cust.shipping_address or '').strip()
                cust_city = str(_cust.city or '').strip()
                cust_state = str(_cust.state or '').strip()
                cust_pincode = str(_cust.pincode or '').strip()
        if not cust_gstin:
            cust_gstin = str((_lead.gstin if (_lead and _lead.gstin) else '') or (_cust.gstin if (_cust and _cust.gstin) else '') or '').strip()
        if _lead and machine_product in ('', 'Process Equipment', 'Industrial Process Equipment', 'Industrial Fabrication Equipment') and _lead.machine_type:
            machine_product = str(_lead.machine_type).strip()
    except Exception:
        pass
    addr_parts = []
    if cust_address:
        addr_parts.append(cust_address)
    low_addr = cust_address.lower()
    loc_tail = [p for p in [cust_city, cust_state] if p and p.lower() not in low_addr]
    loc_line = ', '.join(loc_tail)
    if cust_pincode and cust_pincode not in cust_address:
        loc_line = f"{loc_line} - {cust_pincode}" if loc_line else cust_pincode
    if loc_line:
        addr_parts.append(loc_line)
    full_cust_address = ', '.join(addr_parts)

    # Revisions resolution
    revs = getattr(quotation, 'revisions', None) or payload.get('revisions') or []
    if isinstance(revs, str):
        try:
            revs = json.loads(revs)
        except Exception:
            revs = []
    from apps.core.keys import both_cases
    revs = both_cases(revs) if isinstance(revs, list) else revs   # stored keys are snake_case (payment_terms)

    if not active_revision and revs:
        for r in revs:
            if isinstance(r, dict) and str(r.get('revisionNumber') or '').strip().lower() == cur_rev_num.lower():
                active_revision = r
                break
        if not active_revision and isinstance(revs[-1], dict):
            active_revision = revs[-1]

    active_rev = both_cases(active_revision or {})

    # Revision-specific metadata
    rev_date = active_rev.get('date') or date_str
    prepared_by = active_rev.get('preparedBy') or getattr(quotation, 'sales_person_name', None) or 'Sales & Engineering Division'
    approved_by = active_rev.get('approvedBy') or getattr(quotation, 'approved_by', None) or ''
    exclusions = str(active_rev.get('exclusions') or payload.get('exclusions') or '').strip()
    payment_terms = str(active_rev.get('paymentTerms') or active_rev.get('payment_terms') or payload.get('paymentTerms') or payload.get('payment_terms') or '').strip()
    delivery_time = str(active_rev.get('deliveryTime') or active_rev.get('delivery_time') or payload.get('deliveryTime') or payload.get('delivery_time') or '').strip()
    warranty = str(active_rev.get('warranty') or payload.get('warranty') or '').strip()
    technical_specs = active_rev.get('technicalSpecs') or 'Strictly compliant with ASME Sec VIII Div 1 / IS 2825 standard fabrication codes.'
    scope_of_supply = active_rev.get('scopeOfSupply') or 'Complete engineering design, raw material procurement, precision fabrication, testing, surface preparation and protective coating.'
    terms_and_conditions = active_rev.get('termsAndConditions') or ''

    # Extract items
    items = active_rev.get('items') or getattr(quotation, 'items', None) or payload.get('items') or []
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except Exception:
            items = []
    items = both_cases(items) if isinstance(items, list) else items

    # Financials
    subtotal = 0.0
    try:
        val = active_rev.get('subTotal') if active_rev.get('subTotal') is not None else active_rev.get('subtotal')
        if val is None:
            val = getattr(quotation, 'subtotal', None) or payload.get('subtotal') or payload.get('subTotal')
        subtotal = float(val or 0)
    except (ValueError, TypeError):
        subtotal = 0.0

    tax_amount = 0.0
    try:
        val = active_rev.get('taxAmount') if active_rev.get('taxAmount') is not None else active_rev.get('tax_amount')
        if val is None:
            val = getattr(quotation, 'tax_amount', None) or payload.get('taxAmount') or payload.get('tax_amount')
        tax_amount = float(val or 0)
    except (ValueError, TypeError):
        tax_amount = 0.0

    grand_total = 0.0
    try:
        val = active_rev.get('grandTotal') if active_rev.get('grandTotal') is not None else active_rev.get('grand_total')
        if val is None:
            val = getattr(quotation, 'grand_total', None) or getattr(quotation, 'total_amount', None) or payload.get('grandTotal') or payload.get('grand_total')
        grand_total = float(val or 0)
    except (ValueError, TypeError):
        grand_total = 0.0

    if subtotal == 0 and items:
        subtotal = sum(float(it.get('rate', 0)) * float(it.get('quantity', 1)) for it in items)
    if grand_total == 0:
        grand_total = subtotal + tax_amount

    # A4 with 14mm side margins
    buffer = io.BytesIO()

    printable_width = A4[0] - 28 * mm  # ~182mm = 515.9 pt

    # Design styles
    base_styles = getSampleStyleSheet()

    c_primary = colors.HexColor('#174373')   # Logo navy
    c_dark = colors.HexColor('#1F2937')      # Text primary
    c_muted = colors.HexColor('#5B6478')     # Muted text
    c_bg_card = colors.HexColor('#F4F6FA')   # Light card bg
    c_border = colors.HexColor('#D8DDEA')    # Crisp border
    c_green = colors.HexColor('#047857')     # Emerald green total

    styles = {
        'CompanyTitle': ParagraphStyle(
            'CompanyTitle',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=16,
            leading=19,
            textColor=c_primary,
        ),
        'CompanySub': ParagraphStyle(
            'CompanySub',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=11,
            textColor=colors.HexColor('#3E2723'),
        ),
        'CompanyDetails': ParagraphStyle(
            'CompanyDetails',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=7.5,
            leading=10.5,
            textColor=c_muted,
        ),
        'DocBadge': ParagraphStyle(
            'DocBadge',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=10,
            leading=13,
            textColor=c_primary,
            alignment=TA_RIGHT,
        ),
        'DocMeta': ParagraphStyle(
            'DocMeta',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=11,
            textColor=c_dark,
            alignment=TA_RIGHT,
        ),
        'CardHeading': ParagraphStyle(
            'CardHeading',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=10,
            textColor=c_primary,
            textTransform='uppercase',
        ),
        'CustomerName': ParagraphStyle(
            'CustomerName',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=10,
            leading=13,
            textColor=c_dark,
        ),
        'CardBody': ParagraphStyle(
            'CardBody',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=11,
            textColor=c_dark,
        ),
        'CardBodyMuted': ParagraphStyle(
            'CardBodyMuted',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=7.5,
            leading=10,
            textColor=c_muted,
        ),
        'TableHeader': ParagraphStyle(
            'TableHeader',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_CENTER,
        ),
        'TableHeaderCenter': ParagraphStyle(
            'TableHeaderCenter',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_CENTER,
        ),
        'TableHeaderLeft': ParagraphStyle(
            'TableHeaderLeft',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_LEFT,
        ),
        'TableHeaderRight': ParagraphStyle(
            'TableHeaderRight',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=10,
            textColor=colors.white,
            alignment=TA_RIGHT,
        ),
        'TableCell': ParagraphStyle(
            'TableCell',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=10.5,
            textColor=c_dark,
        ),
        'TableCellBold': ParagraphStyle(
            'TableCellBold',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=10.5,
            textColor=c_dark,
        ),
        'TableCellDesc': ParagraphStyle(
            'TableCellDesc',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=7,
            leading=9,
            textColor=c_muted,
        ),
        'TableCellCenter': ParagraphStyle(
            'TableCellCenter',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=10.5,
            textColor=c_dark,
            alignment=TA_CENTER,
        ),
        'TableCellRight': ParagraphStyle(
            'TableCellRight',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=8,
            leading=10.5,
            textColor=c_dark,
            alignment=TA_RIGHT,
        ),
        'TotalLabel': ParagraphStyle(
            'TotalLabel',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=10.5,
            textColor=c_dark,
            alignment=TA_RIGHT,
        ),
        'TotalValue': ParagraphStyle(
            'TotalValue',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=8,
            leading=10.5,
            textColor=c_dark,
            alignment=TA_RIGHT,
        ),
        'GrandTotalLabel': ParagraphStyle(
            'GrandTotalLabel',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=9.5,
            leading=12,
            textColor=c_primary,
            alignment=TA_RIGHT,
        ),
        'GrandTotalValue': ParagraphStyle(
            'GrandTotalValue',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=10,
            leading=12,
            textColor=c_green,
            alignment=TA_RIGHT,
        ),
        'SectionHeading': ParagraphStyle(
            'SectionHeading',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=9.5,
            leading=12,
            textColor=c_primary,
        ),
        'TermLabel': ParagraphStyle(
            'TermLabel',
            parent=base_styles['Normal'],
            fontName='Helvetica-Bold',
            fontSize=7.5,
            leading=10,
            textColor=c_dark,
        ),
        'TermText': ParagraphStyle(
            'TermText',
            parent=base_styles['Normal'],
            fontName='Helvetica',
            fontSize=7.5,
            leading=10,
            textColor=c_dark,
        ),
    }

    c_accent = colors.HexColor('#E97C39')   # Logo orange

    story = []

    # -------------------------------------------------------------
    # 1. LETTERHEAD BANNER
    # -------------------------------------------------------------
    left_letterhead = [
        Paragraph("UMA TECHNO FAB PVT. LTD.", styles['CompanyTitle']),
        Spacer(1, 1 * mm),
        Paragraph("Designers & Manufacturers of Industrial & Process Equipment", styles['CompanySub']),
        Spacer(1, 0.5 * mm),
        Paragraph("Plot No. 48/B, GIDC Industrial Estate, Makarpura, Vadodara - 390010, Gujarat, India", styles['CompanyDetails']),
        Paragraph("GSTIN: 24AABCU9821R1ZX • PAN: AABCU9821R • CIN: U28112GJ2015PTC084221", styles['CompanyDetails']),
        Paragraph("Email: sales@umatechnofab.com • Web: www.umatechnofab.com", styles['CompanyDetails']),
    ]

    right_meta = [
        Paragraph("COMMERCIAL QUOTATION", styles['DocBadge']),
        Spacer(1, 1 * mm),
        Paragraph(f"<b>Quotation No:</b> {quotation_number}", styles['DocMeta']),
        Paragraph(f"<b>Revision:</b> {cur_rev_num}", styles['DocMeta']),
        Paragraph(f"<b>Date:</b> {format_day(rev_date) if rev_date else 'Today'}", styles['DocMeta']),
        Paragraph(f"<b>Valid Until:</b> {format_day(valid_until)}", styles['DocMeta']),
    ]

    header_table = Table(
        [[logo_flowable(29 * mm), left_letterhead, right_meta]],
        colWidths=[33 * mm, printable_width - 87 * mm, 54 * mm]
    )
    header_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    header_height = header_table.wrap(printable_width, A4[1])[1]

    def draw_letterhead(canv, _doc):
        top = A4[1] - 10 * mm
        header_table.drawOn(canv, 14 * mm, top - header_height)
        canv.saveState()
        canv.setStrokeColor(c_accent)
        canv.setLineWidth(1.8)
        canv.line(14 * mm, top - header_height - 2.5 * mm, A4[0] - 14 * mm, top - header_height - 2.5 * mm)
        canv.restoreState()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=10 * mm + header_height + 5 * mm,
        bottomMargin=17 * mm,
        title=f"Quotation_{quotation_number}_{cur_rev_num}",
        author="UMA TECHNO FAB PVT. LTD."
    )

    # -------------------------------------------------------------
    # 2. CLIENT & QUOTATION DETAILS CARD
    # -------------------------------------------------------------
    left_card = [
        Paragraph("QUOTATION ADDRESSED TO", styles['CardHeading']),
        Spacer(1, 1 * mm),
        Paragraph(customer_name, styles['CustomerName']),
        Paragraph(f"Attn: <b>{contact_person}</b>", styles['CardBody']),
    ]
    if full_cust_address:
        left_card.append(Paragraph(f"Address: {full_cust_address}", styles['CardBodyMuted']))
    if cust_gstin:
        left_card.append(Paragraph(f"GSTIN: <b>{cust_gstin}</b>", styles['CardBodyMuted']))
    left_card.extend([
        Paragraph(f"Email: {contact_email or 'N/A'}", styles['CardBodyMuted']),
        Paragraph(f"Phone / Mobile: {contact_mobile or 'N/A'}", styles['CardBodyMuted']),
    ])

    right_card = [
        Paragraph("PROPOSAL INFORMATION", styles['CardHeading']),
        Spacer(1, 1 * mm),
        Paragraph(f"Equipment Scope: <b>{machine_product}</b>", styles['CardBody']),
        Paragraph(f"Prepared By: <b>{prepared_by}</b>", styles['CardBody']),
        Paragraph(f"Approval Status: <b>{'Approved' if approved_by else 'Official Proposal'}</b>", styles['CardBody']),
        Paragraph(f"Linked Enquiry: {enquiry_id or 'Direct Commercial'}", styles['CardBodyMuted']),
    ]

    card_table = Table(
        [[left_card, right_card]],
        colWidths=[printable_width * 0.50, printable_width * 0.50]
    )
    card_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BACKGROUND', (0, 0), (-1, -1), c_bg_card),
        ('BOX', (0, 0), (-1, -1), 0.75, c_border),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, c_border),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.append(card_table)
    story.append(Spacer(1, 4 * mm))

    # -------------------------------------------------------------
    # 3. BILL OF QUANTITIES & PRICING TABLE
    # -------------------------------------------------------------
    story.append(Paragraph("BILL OF QUANTITIES & PRICING", styles['SectionHeading']))
    story.append(Spacer(1, 2 * mm))

    if not items:
        # Default single row fallback
        items = [{
            'productName': machine_product,
            'description': 'Commercial fabrication and process equipment scope as per technical discussions.',
            'quantity': 1,
            'unit': 'Set',
            'rate': subtotal or grand_total,
            'taxPercent': 18,
            'amount': subtotal or grand_total,
        }]

    has_discount = any(float(itm.get('discountPercent') or itm.get('discount_percent') or 0) > 0 for itm in items)
    gross_subtotal = sum(float(itm.get('rate') or 0) * float(itm.get('quantity') or 1) for itm in items)
    discount_amt = max(0.0, gross_subtotal - subtotal) if has_discount else 0.0

    # Column widths: Total ~516 pt
    if has_discount:
        col_w = [
            22,   # Sr No
            192,  # Description
            48,   # Qty
            66,   # Rate
            42,   # Disc%
            46,   # GST%
            100,  # Total
        ]
        headers = [
            Paragraph("#", styles['TableHeader']),
            Paragraph("Equipment Description & Specifications", styles['TableHeaderLeft']),
            Paragraph("Qty", styles['TableHeaderCenter']),
            Paragraph("Unit Rate", styles['TableHeaderRight']),
            Paragraph("Disc %", styles['TableHeaderCenter']),
            Paragraph("GST %", styles['TableHeaderCenter']),
            Paragraph("Total (Incl. GST)", styles['TableHeaderRight']),
        ]
    else:
        col_w = [
            24,   # Sr No
            224,  # Description
            48,   # Qty
            72,   # Rate
            48,   # GST%
            100,  # Total
        ]
        headers = [
            Paragraph("#", styles['TableHeader']),
            Paragraph("Equipment Description & Specifications", styles['TableHeaderLeft']),
            Paragraph("Qty", styles['TableHeaderCenter']),
            Paragraph("Unit Rate", styles['TableHeaderRight']),
            Paragraph("GST %", styles['TableHeaderCenter']),
            Paragraph("Total (Incl. GST)", styles['TableHeaderRight']),
        ]

    table_data = [headers]

    for idx, itm in enumerate(items, 1):
        p_name = itm.get('productName') or itm.get('product_name') or machine_product or 'Fabrication & Process Equipment'
        p_desc = itm.get('description') or ''
        qty = itm.get('quantity', 1)
        qty_str = format_qty(qty)
        raw_unit = str(itm.get('unit') or '').strip()
        unit = 'Nos' if (not raw_unit or raw_unit == qty_str or raw_unit == str(qty).strip()) else raw_unit
        rate = float(itm.get('rate') or 0)
        disc_pct = float(itm.get('discountPercent') or itm.get('discount_percent') or 0)
        tax_pct = float(itm.get('taxPercent') or itm.get('tax_percent') or 18)
        amt = float(itm.get('amount') or 0) or (rate * float(qty) * (1 - disc_pct / 100.0) * (1 + tax_pct / 100.0))

        desc_flowables = [Paragraph(f"<b>{p_name}</b>", styles['TableCellBold'])]
        desc_lines = itm.get('descriptionLines') if isinstance(itm.get('descriptionLines'), list) else []
        if not desc_lines and p_desc:
            raw_desc = str(p_desc).strip()
            if '\n' in raw_desc:
                pts = raw_desc.split('\n')
            elif '• •' in raw_desc:
                pts = raw_desc.split('• •')
            elif ' • ' in raw_desc:
                pts = raw_desc.split(' • ')
            elif '•' in raw_desc:
                pts = raw_desc.split('•')
            elif '; ' in raw_desc:
                pts = raw_desc.split('; ')
            else:
                pts = [raw_desc]
            desc_lines = pts

        cleaned_bullets = []
        for line in desc_lines:
            ln = str(line).strip().lstrip('•').strip()
            if not ln:
                continue
            if ':' in ln and ln.find(':') < 40:
                lbl, val = ln.split(':', 1)
                cleaned_bullets.append(f"&bull; <b>{lbl.strip()}:</b> {val.strip()}")
            else:
                cleaned_bullets.append(f"&bull; {ln}")

        if cleaned_bullets:
            formatted_html = "<br/>".join(cleaned_bullets)
            desc_flowables.append(Spacer(1, 1 * mm))
            desc_flowables.append(Paragraph(formatted_html, styles['TableCellDesc']))

        row = [
            Paragraph(str(idx), styles['TableCellCenter']),
            desc_flowables,
            Paragraph(f"{qty_str} {unit}", styles['TableCellCenter']),
            Paragraph(format_inr(rate), styles['TableCellRight']),
        ]
        if has_discount:
            row.append(Paragraph(f"{disc_pct:g}%" if disc_pct > 0 else "—", styles['TableCellCenter']))
        row.extend([
            Paragraph(f"{tax_pct:.0f}%", styles['TableCellCenter']),
            Paragraph(format_inr(amt), styles['TableCellRight']),
        ])
        table_data.append(row)

    last_col = len(col_w) - 1
    label_end_col = last_col - 1

    def footer_row(lbl, val_str, lbl_style='TotalLabel', val_style='TotalValue'):
        r = [''] * len(col_w)
        r[2] = Paragraph(lbl, styles[lbl_style])
        r[last_col] = Paragraph(val_str, styles[val_style])
        return r

    footer_rows = []
    if has_discount and discount_amt > 0:
        footer_rows.append(footer_row("Gross Amount (Before Discount):", format_inr(gross_subtotal)))
        footer_rows.append(footer_row("Less: Discount:", f"- {format_inr(discount_amt)}"))
    footer_rows.append(footer_row("Taxable Subtotal:", format_inr(subtotal)))
    footer_rows.append(footer_row("Applicable GST:", format_inr(tax_amount)))
    footer_rows.append(footer_row("Grand Total (INR):", format_inr(grand_total), 'GrandTotalLabel', 'GrandTotalValue'))
    table_data.extend(footer_rows)

    items_table = Table(table_data, colWidths=col_w, repeatRows=1)

    num_item_rows = len(items)
    t_style = [
        ('BACKGROUND', (0, 0), (-1, 0), c_primary),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('GRID', (0, 0), (-1, num_item_rows), 0.5, c_border),
    ]

    # Alternate row background for items
    for r_idx in range(1, num_item_rows + 1):
        if r_idx % 2 == 0:
            t_style.append(('BACKGROUND', (0, r_idx), (-1, r_idx), colors.HexColor('#FAFBFD')))

    # Span bottom total labels
    first_footer = num_item_rows + 1
    grand_row = num_item_rows + len(footer_rows)
    for r_idx in range(first_footer, grand_row + 1):
        t_style.append(('SPAN', (0, r_idx), (1, r_idx)))
        t_style.append(('SPAN', (2, r_idx), (label_end_col, r_idx)))

    t_style.extend([
        ('LINEABOVE', (2, first_footer), (last_col, first_footer), 0.75, c_border),
        ('BACKGROUND', (2, grand_row), (last_col, grand_row), colors.HexColor('#FDF1E8')),
        ('BOX', (2, grand_row), (last_col, grand_row), 1, c_primary),
        ('TOPPADDING', (2, grand_row), (last_col, grand_row), 6),
        ('BOTTOMPADDING', (2, grand_row), (last_col, grand_row), 6),
    ])

    items_table.setStyle(TableStyle(t_style))
    story.append(items_table)
    story.append(Spacer(1, 4 * mm))

    # -------------------------------------------------------------
    # 3B. COMMERCIAL TERMS (Exclusions, Payment Terms, Delivery Time, Warranty)
    # -------------------------------------------------------------
    def _safe_pdf_text(val):
        text = str(val or '').strip()
        return _xml_escape(text).replace('\n', '<br/>') if text else '—'

    def _term_cell(label, val):
        return [
            Paragraph(label, styles['CardHeading']),
            Spacer(1, 0.8 * mm),
            Paragraph(_safe_pdf_text(val), styles['CardBody']),
        ]

    commercial_table = Table(
        [
            [_term_cell("EXCLUSIONS", exclusions), _term_cell("PAYMENT TERMS", payment_terms)],
            [_term_cell("DELIVERY TIME", delivery_time), _term_cell("WARRANTY", warranty)],
        ],
        colWidths=[printable_width * 0.50, printable_width * 0.50]
    )
    commercial_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BACKGROUND', (0, 0), (-1, -1), c_bg_card),
        ('BOX', (0, 0), (-1, -1), 0.75, c_border),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, c_border),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(KeepTogether([
        Paragraph("COMMERCIAL TERMS", styles['SectionHeading']),
        Spacer(1, 1.5 * mm),
        commercial_table,
    ]))
    story.append(Spacer(1, 4 * mm))

    # -------------------------------------------------------------
    # 4. TERMS & CONDITIONS (Only Terms & Conditions)
    # -------------------------------------------------------------
    if not terms_and_conditions:
        terms_and_conditions = (
            "Prices Ex-Works Makarpura, Vadodara. Freight extra at actuals.\n"
            "GST: 18% extra as applicable at the time of final invoicing / dispatch.\n"
            "Payment Terms: 30% advance along with order confirmation, balance 70% against proforma invoice before dispatch.\n"
            "Delivery Schedule: 6 to 8 weeks from date of technically and commercially clear purchase order and approved engineering drawings.\n"
            "Warranty: 12 months from the date of commissioning or 18 months from delivery against manufacturing defects."
        )

    tc_lines = [
        re.sub(r'^\s*(?:\d+[.)]\s+|[•\-*]\s*)', '', line).strip()
        for line in str(terms_and_conditions).split('\n') if line.strip()
    ]
    footer_block = []
    if tc_lines:
        tc_table = Table(
            [[Paragraph(f"{i+1}. {ln}", styles['TableCell'])] for i, ln in enumerate(tc_lines)],
            colWidths=[printable_width]
        )
        tc_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), c_bg_card),
            ('BOX', (0, 0), (-1, -1), 0.6, c_border),
            ('LEFTPADDING', (0, 0), (-1, -1), 7),
            ('RIGHTPADDING', (0, 0), (-1, -1), 7),
            ('TOPPADDING', (0, 0), (-1, -1), 1.5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5),
        ]))
        footer_block += [Paragraph("TERMS & CONDITIONS", styles['SectionHeading']), Spacer(1, 1.5 * mm), tc_table, Spacer(1, 3 * mm)]

    footer_block += [
        Paragraph(
            "This is an official computer-generated quotation proposal issued by UMA ERP on behalf of UMA TECHNO FAB PVT. LTD.",
            ParagraphStyle(
                'FooterNotice',
                parent=base_styles['Normal'],
                fontName='Helvetica-Oblique',
                fontSize=7,
                leading=9,
                textColor=c_muted,
                alignment=TA_CENTER,
            )
        ),
    ]

    footer_table = Table([[item] for item in footer_block], colWidths=[printable_width])
    footer_table.setStyle(TableStyle([
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
    ]))
    if footer_table.wrap(printable_width, A4[1])[1] <= doc.height - 12:
        story.append(BottomAnchored(footer_table))
    else:
        story.extend(footer_block)  # terms longer than a page: let them flow across pages

    # Build the PDF using NumberedCanvas
    doc.build(story, onFirstPage=draw_letterhead, onLaterPages=draw_letterhead, canvasmaker=NumberedCanvas)
    return buffer.getvalue()
