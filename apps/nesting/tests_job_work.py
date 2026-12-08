from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

BASE = '/api/nesting/job-work/'
U = get_user_model()


class JobWorkTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(U.objects.create_superuser(username='boss', password='x', email='a@b.c'))

    def post(self, path, body, expect=201):
        r = self.client.post(BASE + path, body, format='json')
        self.assertEqual(r.status_code, expect, r.content)
        return r.json()

    def test_request_to_payment(self):
        vendor = self.post('vendors/', {'name': 'Shree Benders', 'mobile': '9999999999'})
        wanted = self.post('requests/', {'process': 'Bending', 'items': [{'name': 'Plate', 'qty': 10}]})
        self.assertTrue(wanted['number'].startswith('JWR-'))
        order_body = {'vendor': vendor['id'], 'request': wanted['id'], 'process': 'Bending', 'orderDate': '2026-12-08',
                      'items': [{'name': 'Plate', 'qty': 10, 'rate': 50}]}
        self.post('orders/', order_body, expect=400)                       # not approved yet
        self.post(f"requests/{wanted['id']}/approve/", {}, expect=200)
        order = self.post('orders/', order_body)
        self.assertEqual((order['status'], order['orderValue']), ('open', 500))

        move = {'order': order['id'], 'date': '2026-12-08'}
        self.post('movements/', {**move, 'kind': 'inward', 'items': [{'line': 1, 'qty': 1}]}, expect=400)   # nothing sent
        self.post('movements/', {**move, 'kind': 'outward', 'items': [{'line': 1, 'qty': 11}]}, expect=400)  # too many
        challan = self.post('movements/', {**move, 'kind': 'outward', 'items': [{'line': 1, 'qty': 10}]})
        self.assertTrue(challan['number'].startswith('JWC-'))
        self.post('movements/', {**move, 'kind': 'inward', 'items': [{'line': 1, 'qty': 6, 'rejected': 1}]})
        now = self.client.get(f"{BASE}orders/{order['id']}/").json()
        self.assertEqual((now['status'], now['totals'][0]['withVendor'], now['receivedValue']), ('part_received', 3, 300))
        self.post('movements/', {**move, 'kind': 'inward', 'items': [{'line': 1, 'qty': 3}]})
        self.assertEqual(self.client.get(f"{BASE}orders/{order['id']}/").json()['status'], 'completed')
        self.post(f"orders/{order['id']}/cancel/", {}, expect=400)

        bill_body = {'order': order['id'], 'vendorBillNo': 'SB/12', 'billDate': '2026-12-09', 'amount': 450, 'gstPercent': 18}
        bill = self.post('bills/', bill_body)
        self.assertEqual((bill['gstAmount'], bill['total']), (81.0, 531.0))
        self.post('bills/', bill_body, expect=400)                          # same vendor bill twice
        self.assertTrue(self.post(f"bills/{bill['id']}/pay/", {}, expect=200)['paidDate'])
