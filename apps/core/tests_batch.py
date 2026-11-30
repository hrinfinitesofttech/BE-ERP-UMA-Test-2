from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

U = get_user_model()


class BatchTests(APITestCase):
    def setUp(self):
        self.admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c')
        self.c = APIClient()
        self.c.force_authenticate(self.admin)

    def test_batch_returns_each_list_like_the_single_call(self):
        single = {p: self.c.get(f'/api{p}').json() for p in ('/leads/', '/items/', '/employees/')}
        r = self.c.post('/api/batch/', {'requests': [{'id': str(i), 'path': p} for i, p in enumerate(single)]}, format='json')
        self.assertEqual(r.status_code, 200)
        out = r.json()
        for i, p in enumerate(single):
            self.assertEqual(out[str(i)]['status'], 200)
            self.assertEqual(out[str(i)]['data'], single[p])

    def test_bad_paths_fail_alone(self):
        r = self.c.post('/api/batch/', {'requests': [{'id': 'ok', 'path': '/leads/'}, {'id': 'nf', 'path': '/nothing-here/'},
                                                      {'id': 'x', 'path': 'http://evil'}, {'id': 'self', 'path': '/batch/'}]}, format='json')
        out = r.json()
        self.assertEqual((out['ok']['status'], out['nf']['status'], out['x']['status'], out['self']['status']), (200, 404, 400, 400))

    def test_needs_login_and_keeps_permissions(self):
        self.assertEqual(APIClient().post('/api/batch/', {'requests': [{'id': 'a', 'path': '/leads/'}]}, format='json').status_code in (401, 403), True)
        emp = U.objects.create_user(id='E9', username='e9', password='x', department_name='Production')
        c = APIClient()
        c.force_authenticate(emp)
        alone = c.get('/api/payroll-records/register/?period=2026-10').status_code
        r = c.post('/api/batch/', {'requests': [{'id': 'p', 'path': '/payroll-records/register/?period=2026-10'}]}, format='json')
        self.assertEqual(r.json()['p']['status'], alone)

    def test_limit(self):
        r = self.c.post('/api/batch/', {'requests': [{'id': str(i), 'path': '/leads/'} for i in range(41)]}, format='json')
        self.assertEqual(r.status_code, 400)
