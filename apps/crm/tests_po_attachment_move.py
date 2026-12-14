import base64
import importlib

from django.apps import apps as django_apps
from django.test import TestCase
from rest_framework.test import APIClient

from apps.crm.models import CustomerPO

move = importlib.import_module('apps.crm.migrations.0014_po_attachment_to_file_store')


class PoAttachmentMoveTests(TestCase):
    """A file kept inside the PO as data: text is moved to the file store; the link gives the same bytes back."""

    def test_data_url_becomes_a_download_link(self):
        pdf = b'%PDF-1.4 ' + b'hello purchase order ' * 500
        CustomerPO.objects.create(id='CPO-1', po_number='PO/77', customer_id='C1', customer_name='Acme', po_date='2026-12-01',
                                  received_date='2026-12-01', delivery_date='2026-12-30',
                                  attachment_url='data:application/pdf;base64,' + base64.b64encode(pdf).decode(),
                                  po_document_url='https://example.com/po.pdf')
        move.move_files(django_apps, None)
        po = CustomerPO.objects.get(pk='CPO-1')
        self.assertTrue(po.attachment_url.startswith('/api/design-files/'), po.attachment_url[:60])
        self.assertLess(len(po.attachment_url), 255)
        self.assertEqual(po.po_document_url, 'https://example.com/po.pdf')       # ordinary links stay
        res = APIClient().get(po.attachment_url)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(b''.join(res.streaming_content) if res.streaming else res.content, pdf)
        move.move_files(django_apps, None)                                       # running again changes nothing
        self.assertEqual(CustomerPO.objects.get(pk='CPO-1').attachment_url, po.attachment_url)
