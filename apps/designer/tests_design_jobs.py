from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from .models import DesignJob


class DesignJobUpdateTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(get_user_model().objects.create(username='boss', is_superuser=True))

    def test_refused_edit_of_unknown_job_leaves_no_placeholder(self):
        res = self.client.patch('/api/designer/jobs/DES-PRJ-1-1/', {'status': 'approved', 'productName': 'Tank'}, format='json')
        self.assertEqual(res.status_code, 400)
        self.assertFalse(DesignJob.all_objects.filter(id='DES-PRJ-1-1').exists())
