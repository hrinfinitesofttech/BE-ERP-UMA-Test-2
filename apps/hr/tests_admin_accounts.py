from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.hr.views import attendance_staff


class CompanyAdminTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_user(username='boss', password='x', role_type='admin', is_family_member=True)
        self.staff = User.objects.create_user(username='staff', password='x')

    def punch(self, user, path):
        client = APIClient()
        client.force_authenticate(user)
        return client.post(f'/api/attendance-records/{path}/', {}, format='json')

    def test_admin_never_punches_and_is_not_on_attendance(self):
        self.assertEqual(self.punch(self.boss, 'check-in').status_code, 400)
        self.assertEqual(self.punch(self.boss, 'check-out').status_code, 400)
        self.assertEqual(self.punch(self.staff, 'check-in').status_code, 200)
        ids = [u.id for u in attendance_staff([])]
        self.assertIn(self.staff.id, ids)
        self.assertNotIn(self.boss.id, ids)

    def test_erp_login_flag_round_trips(self):
        client = APIClient()
        client.force_authenticate(User.objects.create_superuser(username='root', password='x', email='r@x.in'))
        res = client.patch(f'/api/employees/{self.staff.id}/', {'erpLogin': True}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()['erpLogin'])
