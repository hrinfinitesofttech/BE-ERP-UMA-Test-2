"""
Offer / Joining / Experience letters, worded exactly as in the company's own templates and printed on the company
letterhead (logo on top, contact numbers and websites at the foot). The offer letter carries the Company Rules &
Regulations as its attached terms and conditions.
"""
import io
from datetime import date

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .company_policy import SECTIONS
from .pdf_common import BLUE, ORANGE, footer_drawer, logo

TYPE_TITLES = {'offer': 'Offer Letter', 'joining': 'Joining Letter', 'experience': 'Experience Letter'}


def fmt_date(d):
    return d.strftime('%d-%m-%Y') if isinstance(d, date) else (str(d) if d else '__________')


def _article(word):
    return 'an' if (word or '').strip()[:1].lower() in 'aeiou' else 'a'


def _pronouns(gender):
    g = (gender or '').strip().lower()
    if g.startswith('f'):
        return {'subject': 'she', 'possessive': 'Her', 'lower_possessive': 'her'}
    if g.startswith('m'):
        return {'subject': 'he', 'possessive': 'His', 'lower_possessive': 'his'}
    return {'subject': 'they', 'possessive': 'Their', 'lower_possessive': 'their'}


def letter_paragraphs(letter, company):
    """The body of each letter as (kind, text) pieces. Wording follows the company's templates."""
    name = letter.employee_name or '__________'
    desig = letter.designation or '__________'
    cname = company.get('name') or 'Uma Techno Fab'
    t = letter.letter_type
    if t == 'offer':
        return {
            'subject': 'Offer Letter',
            'salutation': f'Dear {name},',
            'body': [
                f'I am pleased to inform you that you have been appointed as a <b>{desig}</b> at Uma Techno Fab effective from '
                f'<b>{fmt_date(letter.effective_date)}</b>. Please note that, for security purposes, you will be required to carry a valid ID on your first day.',
                'Attached are the company proposed term and condition regarding your appointment. Should these terms and condition be acceptable to you. '
                'If You are willing to accept this appointment, please sign and return the appointment letter.',
                'We are looking forward to working with you.',
            ],
            'closing': ['Regards,', 'For, Uma Technofab.'],
            'signatory': 'Authorized signatory',
            'employee_sign': False,
        }
    if t == 'joining':
        return {
            'subject': 'Joining Confirmation',
            'salutation': 'Dear Sir/Madam,',
            'to': f'Mr./Ms. {name}',
            'body': [
                f'We are pleased to confirm your joining as <b>{desig}</b> (Designation) in our company with effect from '
                f'<b>{fmt_date(letter.effective_date)}</b> (Joining Date).',
                'You are requested to follow all company rules, regulations and policies during your employment.',
                'We welcome you to our organization and wish you success in your career.',
            ],
            'closing': ['Regards,', f'For {cname}'],
            'signatory': 'Authorized Signatory',
            'employee_sign': True,
        }
    p = _pronouns(letter.gender)
    return {
        'subject': '- Experience Letter',
        'salutation': f'Dear {name},',
        'body': [
            f'This is to certify that <b>{name}</b> worked as {_article(desig)} <b>{desig}</b> in our company from '
            f'<b>{fmt_date(letter.effective_date)}</b> to <b>{fmt_date(letter.end_date)}</b> with our entire satisfaction. '
            f'During {p["lower_possessive"]} working period, {p["subject"]} performed {p["lower_possessive"]} duties sincerely and professionally. '
            f'{p["possessive"]} work performance and behaviour were satisfactory.',
            'We wish all the best in your future endeavours.',
        ],
        'closing': ['Thanking You,', 'For, Uma Techno Fab'],
        'signatory': 'Authorized Signatory',
        'employee_sign': False,
    }


def build_letter(letter, company):
    buf = io.BytesIO()
    draw_footer = footer_drawer(company)
    title = TYPE_TITLES.get(letter.letter_type, 'Letter')
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=14 * mm, bottomMargin=24 * mm,
                            title=f'{title} - {letter.employee_name}', author=company.get('name', ''))
    ss = getSampleStyleSheet()
    norm = ParagraphStyle('norm', parent=ss['Normal'], fontSize=10.5, leading=15.5)
    bold = ParagraphStyle('bold', parent=norm, fontName='Helvetica-Bold')
    right = ParagraphStyle('right', parent=norm, alignment=2)
    center_b = ParagraphStyle('centerb', parent=bold, alignment=1, fontSize=13, textColor=BLUE)
    small = ParagraphStyle('small', parent=norm, fontSize=8.5, leading=11, textColor=colors.HexColor('#475569'))
    head_name = ParagraphStyle('hn', parent=bold, fontSize=14, leading=17, textColor=BLUE)

    story = []
    img = logo(40)
    head = Table([[img or '', [Paragraph(company.get('name', 'Uma Techno Fab'), head_name),
                               Paragraph(company.get('address', ''), small)]]], colWidths=[48 * mm, 118 * mm])
    head.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE'), ('LINEBELOW', (0, 0), (-1, 0), 1.2, ORANGE),
                              ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
    story += [head, Spacer(1, 12)]

    body = letter_paragraphs(letter, company)
    if letter.letter_type == 'joining':
        story += [Paragraph('JOINING LETTER', center_b), Spacer(1, 10)]
    story.append(Paragraph(f'<b>Date:</b> {fmt_date(letter.letter_date)}', right))
    if letter.letter_number:
        story.append(Paragraph(f'Ref: {letter.letter_number}', ParagraphStyle('ref', parent=small, alignment=2)))
    story.append(Spacer(1, 10))
    if body.get('to'):
        story += [Paragraph('To,', norm), Paragraph(body['to'], norm), Spacer(1, 10)]
    story += [Paragraph(f'<b>Subject: {body["subject"]}</b>' if letter.letter_type != 'experience' else f'<b>SUB: {body["subject"]}</b>',
                        ParagraphStyle('subj', parent=bold, alignment=1)), Spacer(1, 12)]
    story += [Paragraph(body['salutation'], norm), Spacer(1, 8)]
    for para in body['body']:
        story += [Paragraph(para, norm), Spacer(1, 8)]
    story.append(Spacer(1, 6))
    for line in body['closing']:
        story.append(Paragraph(line if line.startswith('Regards') or line.startswith('Thanking') else f'<b>{line}</b>', norm))
    story += [Spacer(1, 34), Paragraph(f'<b>{body["signatory"]}</b>', norm)]
    if body['employee_sign']:
        story += [Spacer(1, 16), Paragraph('Employee Signature: ______________', norm)]

    # the offer letter says "attached are the company terms and conditions": attach the Rules & Regulations
    if letter.letter_type == 'offer' and getattr(letter, 'include_rules', True):
        story += [PageBreak(), Paragraph('COMPANY RULES &amp; REGULATIONS', center_b), Spacer(1, 10)]
        for sec in SECTIONS:
            story.append(Paragraph(f'<b>{sec["no"]}. {sec["title"]}</b>', norm))
            for pt in sec['points']:
                story.append(Paragraph(f'- {pt}', norm))
            for h in sec.get('holidays', []):
                story.append(Paragraph(f'{h["name"]} {h["days"]} day{"s" if h["days"] != 1 else ""}', norm))
            story.append(Spacer(1, 8))
        story += [Spacer(1, 18), Paragraph('I have read and accept the above terms and conditions.', norm), Spacer(1, 26),
                  Paragraph('Employee Signature: ______________          Date: ______________', norm)]
    doc.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
    return buf.getvalue()
