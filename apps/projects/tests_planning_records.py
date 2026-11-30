from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase


class PlanningRecordTests(APITestCase):
    def setUp(self):
        self.c = APIClient()
        self.c.force_authenticate(get_user_model().objects.create_superuser(username='boss', password='x', email='a@b.c'))

    def test_saved_unchanged_and_shared(self):
        rec = {'id': 'PLN-1', 'planningNumber': 'PLN-2026-0001', 'projectId': 'PRJ-1', 'status': 'planned',
               'tasks': [{'id': 'ROW-1', 'taskName': 'Cutting', 'department': 'Production', 'progressPercent': 40, 'assignedPersons': ['A']}]}
        self.assertEqual(self.c.post('/api/planning-records/', rec, format='json').status_code, 201)
        got = self.c.get('/api/planning-records/').json()
        self.assertEqual(got[0]['tasks'][0]['progressPercent'], 40)          # keys kept exactly as sent
        rec['tasks'][0]['progressPercent'] = 100
        self.assertEqual(self.c.put('/api/planning-records/PLN-1/', rec, format='json').status_code, 200)
        self.assertEqual(self.c.get('/api/planning-records/PLN-1/').json()['tasks'][0]['progressPercent'], 100)
        self.assertEqual(self.c.patch('/api/planning-records/PLN-1/', {'status': 'completed'}, format='json').json()['tasks'][0]['taskName'], 'Cutting')
        self.assertEqual(len(self.c.get('/api/planning-records/?projectId=PRJ-1').json()), 1)
        self.assertEqual(self.c.delete('/api/planning-records/PLN-1/').status_code, 204)
        self.assertEqual(self.c.get('/api/planning-records/').json(), [])
        self.assertEqual(self.c.post('/api/planning-records/PLN-1/restore/').status_code, 200)
        self.assertEqual(len(self.c.get('/api/planning-records/').json()), 1)

    def test_login_required(self):
        self.assertIn(APIClient().get('/api/planning-records/').status_code, (401, 403))
