from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from apps.purchase.models import PurchaseOrder


class SafeUpdateTests(APITestCase):
    def setUp(self):
        self.c = APIClient()
        self.c.force_authenticate(get_user_model().objects.create_superuser(username='boss', password='x', email='a@b.c'))

    def test_patch_po_status_keeps_the_po(self):
        r = self.c.post('/api/purchase-orders/', {'id': 'PO-1', 'poNumber': 'PO-UTF-1', 'supplierId': 'SUP-9', 'supplierName': 'Jindal',
                                                  'date': '2026-11-01', 'deliveryDate': '2026-12-20', 'items': [], 'grandTotal': 1000}, format='json')
        self.assertIn(r.status_code, (200, 201), r.content)
        r = self.c.patch('/api/purchase-orders/PO-1/', {'status': 'Approved', 'approvedBy': 'Director'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(PurchaseOrder.objects.count(), 1)              # no copy "PO-2026-0002"
        po = PurchaseOrder.objects.get(id='PO-1')
        self.assertEqual(po.status, 'Approved')
        self.assertEqual((po.supplier_name, po.supplier_id, po.date, po.delivery_date), ('Jindal', 'SUP-9', '2026-11-01', '2026-12-20'))

    def test_patch_by_number(self):
        self.c.post('/api/purchase-orders/', {'id': 'PO-2', 'poNumber': 'PO-UTF-2', 'supplierId': 'SUP-9', 'supplierName': 'Jindal', 'items': [], 'status': 'Submitted'}, format='json')
        self.assertEqual(self.c.patch('/api/purchase-orders/PO-UTF-2/', {'revisionNumber': 'Rev-01'}, format='json').status_code, 200)
        self.assertEqual(PurchaseOrder.objects.get(id='PO-2').revision_number, 'Rev-01')
        self.assertEqual(PurchaseOrder.objects.count(), 1)
