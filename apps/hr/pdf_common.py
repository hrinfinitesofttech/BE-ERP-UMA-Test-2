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


_logo_bytes = None


def _small_logo():
    """The logo is 1024px wide (300 KB) but prints ~35 mm wide: shrink it once so every PDF is small and quick."""
    global _logo_bytes
    if _logo_bytes is None:
        import io
        try:
            from PIL import Image as PILImage
            im = PILImage.open(LOGO_PATH).convert('RGBA')
            im.thumbnail((420, 420))
            buf = io.BytesIO()
            im.save(buf, 'PNG', optimize=True)
            _logo_bytes = buf.getvalue()
        except Exception:
            _logo_bytes = LOGO_PATH.read_bytes()
    return _logo_bytes


def logo(width_mm=34):
    """The UMA Techno Fab logo as a flowable, or None when the file is missing (the PDF is still produced)."""
    try:
        import io
        data = _small_logo()
        iw, ih = ImageReader(io.BytesIO(data)).getSize()
        w = width_mm * mm
        img = Image(io.BytesIO(data), width=w, height=w * ih / iw)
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
