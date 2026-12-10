from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User


class BOMTemplateTests(TestCase):
    def test_create_list_edit_delete(self):
        api = APIClient()
        api.force_authenticate(User.objects.create_user(username='des', password='x', first_name='Des'))
        line = {'description': 'TANK SHELL', 'pCode': 'C', 'thk': '5', 'size': '100 X 200', 'mat': 'SS 316', 'quantity': 2}
        res = api.post('/api/designer/bom-templates/', {'name': 'Reactor 5 KL', 'items': [line]}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        pk = res.json()['id']
        saved = api.get(f'/api/designer/bom-templates/{pk}/').json()
        self.assertEqual(saved['items'][0]['pCode'], 'C')
        self.assertEqual(saved['createdBy'], 'Des')
        self.assertEqual(api.patch(f'/api/designer/bom-templates/{pk}/', {'name': 'Reactor 6 KL'}, format='json').status_code, 200)
        self.assertEqual(api.post('/api/designer/bom-templates/', {'name': 'Empty', 'items': []}, format='json').status_code, 400)
        self.assertEqual(api.delete(f'/api/designer/bom-templates/{pk}/').status_code, 204)
        self.assertEqual(api.get(f'/api/designer/bom-templates/{pk}/').status_code, 404)
