"""The REQUIRE letter e-mailed with a purchase request (apps/purchase/rfq_pdf.py)."""
import io
import unittest
from types import SimpleNamespace

from django.test import TestCase

from apps.purchase.models import Supplier
from apps.purchase.rfq_pdf import DEFAULT_TERMS, _terms, generate_rfq_pdf

try:
    from pypdf import PdfReader
except ImportError:  # only used to read the generated PDFs back in tests
    PdfReader = None
needs_pypdf = unittest.skipIf(PdfReader is None, 'pypdf is not installed')


def _text(pdf: bytes) -> str:
    return '\n'.join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)


ITEMS = [
    {'groupTitle': 'SS 316 L HR PLATE', 'itemName': '1500 X 6000 X 4 MM', 'quantity': 600, 'unitOfMeasure': 'KG'},
    {'groupTitle': 'SS 316 L HR PLATE', 'itemName': '1500 X 6000 X 8 MM', 'quantity': 1200, 'unitOfMeasure': 'KG'},
]


class RfqPdfTests(TestCase):
    @needs_pypdf
    def test_letter_has_company_letterhead_and_items(self):
        pdf = generate_rfq_pdf(SimpleNamespace(), {
            'rfqNumber': '233-25/26', 'rfqDate': '2026-03-11', 'supplierName': 'Calico Metal',
            'supplierMobile': '9099911191', 'subject': 'Require for SS 316 L HR plate', 'items': ITEMS,
        })
        self.assertTrue(pdf.startswith(b'%PDF'))
        text = _text(pdf)
        for expected in ['Uma Technofab', 'REQUIRE', 'DATE: 11.03.2026', 'REQ.NO: 233-25/26', 'PAGE NO:1 OF 1',
                         'CALICO METAL.', 'MOB:-9099911191', '24AAEFU9027H1Z3', '1500 X 6000 X 8 MM', '1200 KG',
                         'Thanking you we remain.', 'UMA TECHNOFAB.']:
            self.assertIn(expected, text)
        self.assertIn(b'/Subtype /Image', pdf)   # the company logo

    @needs_pypdf
    def test_long_list_runs_onto_more_pages(self):
        many = [dict(ITEMS[0], itemName=f'1500 X 6000 X {i} MM') for i in range(1, 60)]
        pdf = generate_rfq_pdf(SimpleNamespace(), {'rfqNumber': 'R-1', 'items': many})
        pages = len(PdfReader(io.BytesIO(pdf)).pages)
        self.assertGreater(pages, 1)
        self.assertIn(f'PAGE NO:1 OF {pages}', _text(pdf))
        self.assertIn('1500 X 6000 X 59 MM', _text(pdf))

    @needs_pypdf
    def test_supplier_taken_from_master_by_email(self):
        Supplier.objects.create(id='S-1', name='Mehta Steel', email='buy@mehta.test', mobile='9800000000',
                                address='GIDC Kadi')
        rfq = SimpleNamespace(rfq_number='R-2', supplier_email='buy@mehta.test', items=ITEMS)
        text = _text(generate_rfq_pdf(rfq, {}))
        self.assertIn('MEHTA STEEL.', text)
        self.assertIn('GIDC KADI', text)
        self.assertIn('MOB:-9800000000', text)

    def test_terms(self):
        self.assertEqual(_terms(SimpleNamespace(), {}), DEFAULT_TERMS)
        old_screen = ['Documentation: Please submit your challan & invoices in duplicate and in English only.']
        self.assertEqual(_terms(SimpleNamespace(), {'terms': old_screen}), DEFAULT_TERMS)
        self.assertEqual(_terms(SimpleNamespace(), {'terms': ['Rate valid 7 days & FOR Rajpur']}),
                         ['Rate valid 7 days &amp; FOR Rajpur'])
