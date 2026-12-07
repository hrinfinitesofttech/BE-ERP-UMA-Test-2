from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

U = get_user_model()


class HRRecordTests(APITestCase):
    def setUp(self):
        self.admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c')
        self.worker = U.objects.create_user(id='E9', username='e9', password='x', department_name='Production')

    def test_roster_and_settlement_are_saved_and_updated(self):
        self.client.force_authenticate(self.admin)
        for path in ('/api/shift-rosters/', '/api/full-final-settlements/'):
            body = {'id': 'R-1', 'employeeId': 'E9', 'employeeName': 'Worker', 'netFinalPayable': 500}
            r = self.client.post(path, body, format='json')
            self.assertEqual(r.status_code, 201, r.content)
            self.assertEqual(self.client.post(path, body, format='json').status_code, 400)
            self.assertEqual(self.client.patch(path + 'R-1/', {'paymentStatus': 'Paid'}, format='json').status_code, 200)
            row = self.client.get(path).json()
            row = (row.get('results', row) if isinstance(row, dict) else row)[0]
            self.assertEqual((row['employeeId'], row['employeeName'], row['paymentStatus'], row['netFinalPayable']),
                             ('E9', 'Worker', 'Paid', 500))
            self.assertEqual(self.client.delete(path + 'R-1/').status_code, 204)

    def test_staff_cannot_write_or_see_others(self):
        self.client.force_authenticate(self.admin)
        self.client.post('/api/full-final-settlements/', {'id': 'F-1', 'employeeId': 'E1'}, format='json')
        self.client.force_authenticate(self.worker)
        self.assertEqual(self.client.post('/api/full-final-settlements/', {'id': 'F-2', 'employeeId': 'E9'}, format='json').status_code, 403)
        self.assertEqual(self.client.get('/api/full-final-settlements/F-1/').status_code, 404)
