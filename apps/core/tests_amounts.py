"""Project amounts are shown to admins only, and others cannot overwrite them."""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from apps.projects.models import ProjectJobMaster

U = get_user_model()


class ProjectAmountTests(APITestCase):
    def setUp(self):
        self.admin = U.objects.create_user(id='A1', username='boss', password='x', role_type='admin')
        self.staff = U.objects.create_user(id='S1', username='staff', password='x', role_type='employee', data_scope='all')
        ProjectJobMaster.objects.create(id='PRJ-1', project_number='PRJ-1', job_number='JOB-1', customer_id='C1',
                                        customer_name='Acme', product_name='Tank', order_value=500000,
                                        start_date='2026-12-01', target_delivery_date='2027-01-01')

    def get(self, user, path='/api/project-jobs/PRJ-1/'):
        self.client.force_authenticate(user)
        r = self.client.get(path)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def test_only_admins_see_the_value(self):
        self.assertEqual(self.get(self.admin)['orderValue'], 500000)
        data = self.get(self.staff)
        self.assertEqual(data['orderValue'], 0)
        self.assertNotIn('500000', str(data))
        self.assertNotIn('500000', str(self.get(self.staff, '/api/job-360/JOB-1/')))

    def test_saving_by_others_keeps_the_value(self):
        self.client.force_authenticate(self.staff)
        r = self.client.patch('/api/project-jobs/PRJ-1/', {'orderValue': 0, 'priority': 'high'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        p = ProjectJobMaster.objects.get(id='PRJ-1')
        self.assertEqual((p.order_value, p.priority), (500000, 'high'))
