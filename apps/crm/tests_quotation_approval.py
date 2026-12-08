from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from .models import Quotation
from .quotation_pdf import format_inr

U = get_user_model()


def rows(rate):
    return [{'revisionNumber': 'Rev-00', 'status': 'draft', 'items': [{'productName': 'Tank', 'quantity': 1, 'rate': rate, 'taxPercent': 18}]}]


class QuotationApprovalTests(APITestCase):
    def setUp(self):
        self.staff = U.objects.create_user(id='S1', username='staff', password='x', department_name='CRM & Sales',
                                           role_type='employee', role_name='CRM Employee / Sales Engineer')
        self.manager = U.objects.create_user(id='M1', username='deep', password='x', department_name='CRM & Sales',
                                             role_type='department_manager', first_name='Deep')
        Quotation.objects.create(id='QT-1', quotation_number='QT-1', date='2026-12-08', valid_until='2027-01-07',
                                 customer_id='C1', customer_name='Acme', contact_person='A', revisions=rows(100),
                                 current_revision='Rev-00', status='draft')

    def as_(self, user):
        self.client.force_authenticate(user)

    def status(self, value, **extra):
        return self.client.post('/api/quotations/QT-1/update-status/', {'status': value, 'revisionNumber': 'Rev-00', **extra}, format='json')

    def approved_by(self):
        return self.client.get('/api/quotations/QT-1/').json()['revisions'][0].get('approvedBy')

    def test_staff_can_send_only_after_the_manager_approves(self):
        self.as_(self.staff)
        self.assertEqual(self.client.get('/api/quotations/QT-1/pdf/').status_code, 403)
        self.assertEqual(self.client.post('/api/quotations/QT-1/send-email/', {'recipientEmail': 'a@b.c'}, format='json').status_code, 403)
        self.assertEqual(self.status('sent').status_code, 403)
        self.assertEqual(self.status('approved').status_code, 403)

        self.as_(self.manager)
        self.assertEqual(self.status('approved').status_code, 200)
        self.assertEqual(self.approved_by(), 'Deep')

        self.as_(self.staff)
        self.assertEqual(self.client.get('/api/quotations/QT-1/pdf/').status_code, 200)
        self.assertEqual(self.status('sent').status_code, 200)

    def test_changing_the_price_needs_a_new_approval(self):
        self.as_(self.manager)
        self.status('approved')
        Quotation.objects.filter(id='QT-1').update(revisions=rows(50))
        self.as_(self.staff)
        self.assertIsNone(self.approved_by())
        self.assertEqual(self.client.get('/api/quotations/QT-1/pdf/').status_code, 403)
        self.as_(self.manager)
        self.assertEqual(self.status('approved').status_code, 200)

    def test_approval_typed_into_a_quotation_does_not_count(self):
        forged = rows(100)
        forged[0].update(approvedBy='Deep', status='approved')
        Quotation.objects.filter(id='QT-1').update(revisions=forged)
        self.as_(self.staff)
        self.assertIsNone(self.approved_by())
        self.assertEqual(self.client.get('/api/quotations/QT-1/pdf/').status_code, 403)

    def test_money_is_written_like_on_screen(self):
        self.assertTrue(format_inr(1234567.5).endswith('12,34,568'))
        self.assertTrue(format_inr(500).endswith('500'))
