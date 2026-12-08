from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from .models import Exhibition


class ExhibitionExpenseTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(get_user_model().objects.create_superuser(username='boss', password='x', email='a@b.c'))
        Exhibition.objects.create(id='EXPO-1', expo_name='ENGIMACH', location='Gandhinagar', start_date='2026-12-01', end_date='2026-12-03')

    def total(self):
        return Exhibition.objects.get(id='EXPO-1').actual_expenses

    def add(self, amount):
        return self.client.post('/api/exhibition-expenses/', {'id': 'DOC-1', 'exhibitionId': 'EXPO-1', 'date': '2026-12-01',
                                'category': 'Stall Rent', 'amount': amount, 'paidBy': 'Ajay', 'paymentMode': 'UPI'}, format='json')

    def test_total_follows_the_expenses(self):
        first = self.add(5000)
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual((first.json()['paidBy'], first.json()['paymentMode'], first.json()['exhibitionId']), ('Ajay', 'UPI', 'EXPO-1'))
        self.add(1250.50)
        self.assertEqual(self.total(), 6250.5)
        url = f"/api/exhibition-expenses/{first.json()['id']}/"
        self.client.patch(url, {'amount': 4000}, format='json')
        self.assertEqual(self.total(), 5250.5)
        self.assertEqual(len(self.client.get('/api/exhibition-expenses/?exhibition_id=EXPO-1').json()), 2)
        self.client.delete(url)
        self.assertEqual(self.total(), 1250.5)

    def test_amount_must_be_positive(self):
        self.assertEqual(self.add(0).status_code, 400)
        self.assertEqual(self.add(-10).status_code, 400)
