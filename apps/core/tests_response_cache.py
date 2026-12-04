from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from erp_backend import response_cache

U = get_user_model()


def client_for(user):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(user).access_token}')
    return c


class ResponseCacheTests(APITestCase):
    def setUp(self):
        response_cache.clear()
        self.admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c')
        self.c = client_for(self.admin)

    def test_second_read_is_served_from_the_store_and_a_write_shows_at_once(self):
        r1 = self.c.get('/api/customers/')
        self.assertEqual(r1['X-Cache'], 'MISS')
        r2 = self.c.get('/api/customers/')
        self.assertEqual(r2['X-Cache'], 'HIT')
        self.assertEqual(r1.json(), r2.json())
        ok = self.c.post('/api/customers/', {'id': 'C9', 'customerCode': 'C9', 'companyName': 'Cache Co', 'contactPerson': 'A',
                                             'mobile': '9876543210'}, format='json')
        self.assertLess(ok.status_code, 300, ok.content)
        r3 = self.c.get('/api/customers/')
        self.assertEqual(r3['X-Cache'], 'MISS')
        self.assertIn('Cache Co', r3.content.decode())

    def test_batch_uses_the_store_and_sees_new_records(self):
        body = {'requests': [{'id': 'c', 'path': '/customers/'}]}
        first = self.c.post('/api/batch/', body, format='json').json()['c']['data']
        self.assertEqual(self.c.post('/api/batch/', body, format='json').json()['c']['data'], first)
        self.c.post('/api/customers/', {'id': 'C8', 'customerCode': 'C8', 'companyName': 'Batch Co', 'contactPerson': 'A',
                                        'mobile': '9876543210'}, format='json')
        after = self.c.post('/api/batch/', body, format='json').json()['c']['data']
        self.assertIn('Batch Co', str(after))

    def test_each_user_has_own_answers_and_anonymous_is_never_kept(self):
        self.c.get('/api/customers/')
        emp = U.objects.create_user(id='E7', username='e7', password='x')
        r = client_for(emp).get('/api/customers/')
        self.assertNotEqual(r.get('X-Cache'), 'HIT')
        self.assertIn(APIClient().get('/api/customers/').status_code, (401, 403))

    def test_failed_write_keeps_the_store(self):
        self.c.get('/api/customers/')
        bad = self.c.post('/api/customers/', {'id': 'C1', 'customerCode': 'C1', 'companyName': 'X', 'gstin': '27AAPFU0939F1ZX'}, format='json')
        self.assertEqual(bad.status_code, 400, bad.content)       # wrong GSTIN check digit: refused
        self.assertEqual(self.c.get('/api/customers/')['X-Cache'], 'HIT')


    def test_a_write_only_drops_answers_that_read_the_changed_table(self):
        self.c.get('/api/customers/')
        self.c.get('/api/item-categories/')
        self.c.post('/api/customers/', {'id': 'C5', 'customerCode': 'C5', 'companyName': 'Only Co', 'contactPerson': 'A',
                                        'mobile': '9876543210'}, format='json')
        self.assertEqual(self.c.get('/api/item-categories/')['X-Cache'], 'HIT')
        self.assertEqual(self.c.get('/api/customers/')['X-Cache'], 'MISS')

    def test_tables_read_are_noted(self):
        with response_cache.tracking() as t:
            self.c.get('/api/customers/')
        self.assertIn('crm_customer', t.read)
        self.assertFalse(t.written)


    def test_data_changes_number_grows_after_a_save(self):
        before = self.c.get('/api/data-changes/').json()['changed']
        self.c.post('/api/customers/', {'id': 'C4', 'customerCode': 'C4', 'companyName': 'Tick Co', 'contactPerson': 'A',
                                        'mobile': '9876543210'}, format='json')
        after = self.c.get('/api/data-changes/').json()['changed']
        self.assertGreater(int(after), int(before))
