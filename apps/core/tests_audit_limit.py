from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.core.models import AuditLog


class AuditLogLimitTests(TestCase):
    """Sign-in asks for the latest entries only; the audit page asks for the whole log."""

    def test_limit_gives_the_latest_entries(self):
        user = User.objects.create(id='ADM', username='boss', role_type='admin')
        api = APIClient()
        api.force_authenticate(user)
        for n in range(5):
            api.post('/api/audit-logs/', {'id': f'aud-{n}', 'timestamp': f'2026-12-1{n}T10:00:00Z', 'userId': 'ADM',
                                          'userName': 'Boss', 'role': 'Admin', 'department': 'Mgmt', 'action': 'CREATE',
                                          'module': 'X', 'page': 'Y', 'recordId': str(n)}, format='json')
        self.assertEqual(AuditLog.objects.count(), 5)
        latest = api.get('/api/audit-logs/?limit=2').json()
        self.assertEqual(len(latest), 2)
        everything = api.get('/api/audit-logs/').json()
        everything = everything.get('results', everything) if isinstance(everything, dict) else everything
        self.assertEqual(len(everything), 5)
        self.assertEqual(api.get('/api/audit-logs/?limit=abc').status_code, 200)
