"""Approval Setup: a person's requests go to the approver an admin chose for them."""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from apps.crm.models import Quotation
from apps.hr.models import WFHRequest

U = get_user_model()


class ApprovalRouteTests(APITestCase):
    def setUp(self):
        def user(uid, name, role='employee', dept='CRM & Sales', first=None):
            return U.objects.create_user(id=uid, username=name, password='x', role_type=role, department_name=dept,
                                         role_name='CRM Employee / Sales Engineer', first_name=first or name.title())
        self.root = user('R1', 'root', 'super_admin', 'Management')
        self.deep = user('D1', 'deep', 'admin')
        self.other = user('A2', 'kanti', 'admin', 'Project Management')
        self.sakshi = user('S1', 'sakshi')
        self.helper = user('H1', 'helper', dept='Store & Inventory')

    def as_(self, who):
        self.client.force_authenticate(who)

    def route(self, who, approver, by=None):
        self.as_(by or self.root)
        return self.client.post('/api/approval-routes/', {'userIds': [who.id], 'approverId': approver.id if approver else ''}, format='json')

    def inbox(self, who):
        self.as_(who)
        return [i['ref'] for i in self.client.get('/api/approvals-inbox/').json()['items']]

    def quotation(self):
        self.as_(self.sakshi)
        r = self.client.post('/api/quotations/', {
            'customerId': 'C1', 'customerName': 'DJ PLT', 'status': 'internal_review', 'date': '2026-12-11',
            'validUntil': '2027-01-10', 'currentRevision': 'Rev-00',
            'revisions': [{'revisionNumber': 'Rev-00', 'status': 'internal_review',
                           'items': [{'productName': 'Tank', 'quantity': 1, 'rate': 100}]}]}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        return Quotation.objects.get(customer_name='DJ PLT')

    def test_a_new_quotation_waits_in_the_approvers_box(self):
        q = self.quotation()
        self.assertEqual(q.sales_person_id, 'S1')
        self.assertIn(q.quotation_number, self.inbox(self.deep))
        self.assertEqual(self.route(self.sakshi, self.deep).status_code, 200)
        self.assertIn(q.quotation_number, self.inbox(self.deep))
        self.assertIn(q.quotation_number, self.inbox(self.root))
        self.assertNotIn(q.quotation_number, self.inbox(self.other))
        self.as_(self.other)
        r = self.client.post(f'/api/quotations/{q.id}/approve/')
        self.assertEqual(r.status_code, 403)
        self.assertIn('Deep', r.json()['error'])
        self.as_(self.deep)
        self.assertTrue(self.client.get(f'/api/quotations/{q.id}/').json()['canIApprove'])
        self.assertEqual(self.client.post(f'/api/quotations/{q.id}/approve/').status_code, 200)
        self.assertNotIn(q.quotation_number, self.inbox(self.deep))

    def test_an_ordinary_employee_chosen_as_approver_can_approve_and_reject(self):
        q = self.quotation()
        self.route(self.sakshi, self.helper)
        self.assertIn(q.quotation_number, self.inbox(self.helper))
        self.as_(self.helper)
        r = self.client.post(f'/api/quotations/{q.id}/reject/', {'reason': 'price'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_requests_of_an_employee_follow_the_route(self):
        w = WFHRequest.objects.create(id='WFH-1', wfh_number='WFH-1', employee_id='S1', employee_name='Sakshi',
                                      from_date='2026-12-14', to_date='2026-12-14', number_of_days=1, reason='x')
        self.as_(self.sakshi)  # nobody approves their own, and a colleague cannot either
        self.assertEqual(self.client.post('/api/wfh-requests/WFH-1/approve/').status_code, 403)
        self.route(self.sakshi, self.helper)
        self.assertIn('WFH-1', self.inbox(self.helper))
        self.assertNotIn('WFH-1', self.inbox(self.deep))
        self.as_(self.deep)
        self.assertEqual(self.client.post('/api/wfh-requests/WFH-1/approve/').status_code, 403)
        self.as_(self.helper)
        self.assertEqual(self.client.post('/api/wfh-requests/WFH-1/approve/').status_code, 200)
        w.refresh_from_db()
        self.assertEqual(w.status, 'Approved')

    def test_only_admins_set_approvers_and_not_their_own(self):
        self.assertEqual(self.route(self.sakshi, self.deep, by=self.sakshi).status_code, 403)
        self.assertEqual(self.route(self.deep, self.helper, by=self.deep).status_code, 403)
        self.assertEqual(self.route(self.sakshi, self.deep, by=self.deep).status_code, 200)
        self.as_(self.sakshi)
        self.assertEqual(self.client.get('/api/approval-routes/').status_code, 403)
        self.route(self.deep, self.deep)  # choosing oneself changes nothing
        self.deep.refresh_from_db()
        self.assertEqual(self.deep.approver_id, '')
