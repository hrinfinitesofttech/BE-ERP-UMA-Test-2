"""Shared bits for the HR PDFs (payslip, letters): company logo and the letterhead footer with the contact numbers."""
from pathlib import Path

from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image

LOGO_PATH = Path(settings.BASE_DIR) / 'static' / 'uma-logo.png'
BLUE = colors.HexColor('#1B3F73')
ORANGE = colors.HexColor('#E67E22')


def logo(width_mm=34):
    """The UMA Techno Fab logo as a flowable, or None when the file is missing (the PDF is still produced)."""
    try:
        iw, ih = ImageReader(str(LOGO_PATH)).getSize()
        w = width_mm * mm
        img = Image(str(LOGO_PATH), width=w, height=w * ih / iw)
        img.hAlign = 'LEFT'
        return img
    except Exception:
        return None


def contact_line(company):
    """'Contact :- 99... / 98...' and the websites, as printed at the foot of the company documents."""
    parts = []
    if company.get('phone'):
        parts.append(f"Contact :- {company['phone']}")
    if company.get('website'):
        parts.append(company['website'])
    return '   |   '.join(parts)


def footer_drawer(company):
    """Page callback for SimpleDocTemplate: a thin line and the contact numbers / websites at the bottom of every page."""
    text = contact_line(company)

    def draw(canvas, doc):
        if not text:
            return
        canvas.saveState()
        w, _h = doc.pagesize
        canvas.setStrokeColor(ORANGE)
        canvas.setLineWidth(0.8)
        canvas.line(14 * mm, 15 * mm, w - 14 * mm, 15 * mm)
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#475569'))
        canvas.drawCentredString(w / 2, 10.5 * mm, text)
        canvas.restoreState()

    return draw
