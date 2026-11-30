"""Payslip PDF (reportlab). Uses 'Rs.' because the built-in PDF fonts have no rupee glyph."""
import io
import zipfile
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .pdf_common import BLUE, footer_drawer, logo

_ONES = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen',
         'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen']
_TENS = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']


def _two(n):
    return _ONES[n] if n < 20 else (_TENS[n // 10] + (' ' + _ONES[n % 10] if n % 10 else ''))


def _three(n):
    out = ''
    if n >= 100:
        out += _ONES[n // 100] + ' Hundred'
        n %= 100
        if n:
            out += ' '
    return out + (_two(n) if n else '')


def amount_in_words(amount):
    """Indian numbering: 1,23,456.50 -> 'One Lakh Twenty Three Thousand Four Hundred Fifty Six Rupees and Fifty Paise Only'."""
    amt = Decimal(str(amount or 0)).quantize(Decimal('0.01'))
    neg = amt < 0
    amt = abs(amt)
    rupees, paise = int(amt), int((amt - int(amt)) * 100)
    if rupees == 0 and paise == 0:
        return 'Zero Rupees Only'
    parts = []
    for div, name in ((10000000, 'Crore'), (100000, 'Lakh'), (1000, 'Thousand')):
        if rupees >= div:
            parts.append(_three(rupees // div) + ' ' + name)
            rupees %= div
    if rupees:
        parts.append(_three(rupees))
    words = ' '.join(parts) or 'Zero'
    out = f'{words} Rupees' + (f' and {_two(paise)} Paise' if paise else '') + ' Only'
    return ('Minus ' if neg else '') + out


def _n(v):
    v = Decimal(str(v or 0))
    return f'{v:,.2f}'


def _day(v):
    v = Decimal(str(v or 0))
    return f'{v:g}'


def _hm(hours):
    """7.5 -> '7:30' (the slip shows hours as h:mm)."""
    total = int(round(float(Decimal(str(hours or 0))) * 60))
    return f'{total // 60}:{total % 60:02d}'


def _slip_month(month_year):
    """'November 2026' -> 'November - 2026' (as on the company's slip)."""
    parts = str(month_year or '').split()
    return f'{parts[0]} - {parts[1]}' if len(parts) == 2 else str(month_year or '')


def build_payslip(rec, company):
    """Pay slip in the company's own format: UMA TECHNOFAB / PAY SLIP FOR THE MONTH OF ..., Earning | Deduction, Net Payable."""
    buf = io.BytesIO()
    draw_footer = footer_drawer(company)
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=20 * mm,
                            title=f'Payslip {rec.employee_name} {rec.month_year}', author=company.get('name', ''))
    ss = getSampleStyleSheet()
    norm = ParagraphStyle('norm', parent=ss['Normal'], fontSize=9, leading=11)
    bold = ParagraphStyle('bold', parent=norm, fontName='Helvetica-Bold')
    right = ParagraphStyle('right', parent=norm, alignment=2)
    right_b = ParagraphStyle('rightb', parent=right, fontName='Helvetica-Bold')
    center_b = ParagraphStyle('centerb', parent=bold, alignment=1)
    title = ParagraphStyle('title', parent=bold, alignment=1, fontSize=14, leading=17, textColor=BLUE)
    small = ParagraphStyle('small', parent=norm, fontSize=7.5, leading=9, textColor=colors.HexColor('#475569'))
    grid = colors.HexColor('#94a3b8')
    W = 182 * mm

    def D(v):
        return Decimal(str(v or 0))

    story = []
    img = logo(30)
    head_rows = [[img or '', Paragraph('UMA TECHNOFAB', title), '']]
    head = Table(head_rows, colWidths=[40 * mm, 102 * mm, 40 * mm])
    head.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)]))
    story += [head]

    banner = Table([[Paragraph(f'PAY SLIP FOR THE MONTH OF {_slip_month(rec.month_year)}', center_b)]], colWidths=[W])
    banner.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 0.7, grid), ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#eef2f7')),
                                ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4)]))
    story += [banner]

    def cell(label, value, style=norm):
        return Paragraph(f'<b>{label}</b> {value}', style)

    absent = max(D(rec.loss_of_pay_days), Decimal('0'))
    info = Table([
        [Paragraph('<b>Empcode</b>', norm), Paragraph(str(rec.employee_id or ''), norm), Paragraph('<b>Dept. Name</b>', norm), Paragraph(str(rec.department or ''), norm)],
        [Paragraph('<b>Emp. Name</b>', norm), Paragraph(str(rec.employee_name or ''), bold), Paragraph('<b>Designation</b>', norm), Paragraph(str(rec.designation or ''), norm)],
        [cell('Tot. Pre:', _day(rec.present_days)), cell('Tot. WO:-', _day(rec.weekly_offs)), cell('Tot. HL:-', _day(rec.holidays)),
         cell('Tot. Leave:-', _day(rec.leave_days))],
        [Paragraph('<b>Total Absent</b>', norm), Paragraph(_day(absent), norm), Paragraph('<b>Total Work+OT</b>', norm),
         Paragraph(f'{_hm(rec.work_hours)}  (OT {_hm(rec.overtime_hours)})', norm)],
        [Paragraph('<b>Paid Days</b>', norm), Paragraph(_day(rec.paid_days), norm), Paragraph('<b>BS/Reference</b>', norm), Paragraph(str(rec.payroll_number or ''), norm)],
    ], colWidths=[34 * mm, 57 * mm, 34 * mm, 57 * mm])
    info.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.5, grid), ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))
    story += [info]

    # ---- Earning | Deduction, using the company's heads
    earn = [('Basic', rec.basic_salary), ('HRA', rec.hra), ('Washing', rec.washing_allowance), ('Convenience', rec.conveyance_allowance),
            ('Bonus', rec.bonus), ('Total OT', rec.overtime_amount)]
    extra_earn = [('Medical', rec.medical_allowance), ('Special Allowance', rec.special_allowance), ('Other Earnings', rec.other_earnings),
                  ('Reimbursements', rec.reimbursement_amount)]
    # records made before the engine only hold one combined "allowances" figure
    if not any(D(v) for _, v in [earn[3]] + extra_earn[:2]) and D(rec.allowances):
        extra_earn[0] = ('Allowances', rec.allowances)
    earn += [(a, b) for a, b in extra_earn if D(b) != 0]

    ded = [('Advance', rec.advance_recovery), ('Due Loan', rec.due_loan_recovery), ('Rasan', rec.rasan_recovery), ('Other', rec.other_deductions),
           ('PF', rec.pf_deduction), ('ESI', rec.esi_deduction), ('PT', rec.pt_deduction)]
    if D(rec.tds_deduction) != 0:
        ded.append(('TDS', rec.tds_deduction))
    # an older record that only knows the combined loan figure
    split = D(rec.advance_recovery) + D(rec.due_loan_recovery) + D(rec.rasan_recovery)
    if D(rec.loan_advance_recovery) > split:
        ded[1] = ('Due Loan', D(rec.due_loan_recovery) + (D(rec.loan_advance_recovery) - split))

    rows = max(len(earn), len(ded))
    earn += [('', None)] * (rows - len(earn))
    ded += [('', None)] * (rows - len(ded))
    total_earn = D(rec.gross_earnings) + D(rec.reimbursement_amount)
    data = [[Paragraph('<b>Earning</b>', center_b), '', Paragraph('<b>Deduction</b>', center_b), '']]
    for (a, av), (d, dv) in zip(earn, ded):
        data.append([Paragraph(a, norm), Paragraph(_n(av) if av is not None else '', right),
                     Paragraph(d, norm), Paragraph(_n(dv) if dv is not None else '', right)])
    data.append([Paragraph('<b>Total Earning</b>', norm), Paragraph(f'<b>{_n(total_earn)}</b>', right),
                 Paragraph('<b>Total Deduct.</b>', norm), Paragraph(f'<b>{_n(rec.total_deductions)}</b>', right)])
    data.append([Paragraph('<b>Net Payable</b>', ParagraphStyle('np', parent=norm, fontSize=11)),
                 Paragraph(f'<b>{_n(rec.net_salary)}</b>', ParagraphStyle('npv', parent=right_b, fontSize=11)), '', ''])
    t = Table(data, colWidths=[56 * mm, 35 * mm, 56 * mm, 35 * mm])
    t.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, grid), ('SPAN', (0, 0), (1, 0)), ('SPAN', (2, 0), (3, 0)), ('SPAN', (1, -1), (3, -1)),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#eef2f7')), ('BACKGROUND', (0, -2), (-1, -2), colors.HexColor('#f1f5f9')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#fdf0e3')), ('ALIGN', (1, -1), (1, -1), 'RIGHT'),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))
    story += [t, Spacer(1, 5), Paragraph(f'<i>{amount_in_words(rec.net_salary)}</i>', small)]

    if rec.status == 'Paid' and rec.paid_date:
        story.append(Paragraph(f'Paid on {rec.paid_date:%d %b %Y} via {rec.payment_mode or "Bank Transfer"}'
                               + (f' (Ref: {rec.payment_ref})' if rec.payment_ref else ''), small))
    story += [Spacer(1, 14), Paragraph('* This is computer generated report no signature required', small)]
    doc.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
    return buf.getvalue()


def safe_name(rec):
    return ''.join(c if c.isalnum() else '_' for c in f'{rec.employee_name}_{rec.employee_id}_{rec.month_year}').strip('_') + '.pdf'


def build_zip(records, company):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for r in records:
            z.writestr(safe_name(r), build_payslip(r, company))
    return out.getvalue()
