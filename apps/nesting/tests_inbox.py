from datetime import date

from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.hr.models import LeaveRequest

from .models import NestingWork


class ApprovalsInboxTests(TestCase):
    """Each approver sees only what they can decide themselves."""

    def inbox(self, user):
        client = APIClient()
        client.force_authenticate(user)
        res = client.get('/api/approvals-inbox/')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_only_own_approvals(self):
        make = lambda i, role, dept: User.objects.create(id=i, username=i, role_type=role, department_name=dept)
        admin = make('adm', 'admin', 'Management')
        prj = make('prj', 'department_manager', 'Project Management')
        crm = make('crm', 'department_manager', 'CRM & Sales')
        worker = make('wrk', 'employee', 'CRM & Sales')
        NestingWork.objects.create(task_name='Ring', quantity=2, project_name='P1', status='requested')
        leave = LeaveRequest.objects.create(
            id='L1', leave_number='LV-1', employee_id='wrk', employee_name='Worker', department='CRM & Sales',
            leave_type_id='x', leave_name='Casual', from_date=date(2026, 12, 1),
            to_date=date(2026, 12, 1), reason='x')
        kinds = lambda u: sorted(i['type'] for i in self.inbox(u)['items'])
        self.assertEqual(kinds(admin), ['leave', 'nesting'])
        self.assertEqual(kinds(prj), ['nesting'])
        self.assertEqual(kinds(crm), ['leave'])
        self.assertEqual(kinds(worker), [])
        self.assertFalse(self.inbox(worker)['isApprover'])
        self.assertEqual(leave.status, 'Pending')
