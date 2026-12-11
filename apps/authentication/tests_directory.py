from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

U = get_user_model()


class StaffDirectoryTests(APITestCase):
    def test_every_employee_sees_names_but_no_private_data(self):
        me = U.objects.create_user(id='E1', username='uma.des.one', password='x', department_name='Designer & Engineering')
        U.objects.create_user(id='E2', username='uma.nst.two', password='x', first_name='Sahid', mobile='9999999999',
                              email='s@x.com', department_name='Nesting Programming')
        self.client.force_authenticate(me)
        r = self.client.get('/api/employees/directory/')
        self.assertEqual(r.status_code, 200, r.content)
        other = next(p for p in r.json() if p['id'] == 'E2')
        self.assertEqual(other['departmentName'], 'Nesting Programming')
        self.assertNotIn('9999999999', str(r.json()))
        self.assertNotIn('uma.nst', str(r.json()))
