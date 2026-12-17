import copy

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from apps.organization.models import Department
from .plan_access import dept_key


def task(i, name, dept, status='pending', pct=0):
    return {'id': f'T{i}', 'taskName': name, 'department': dept, 'status': status, 'progressPercent': pct,
            'assignedPersons': [], 'startDate': '2026-12-17', 'endDate': '2026-12-18'}


class PlanAccessTests(APITestCase):
    """Each department moves only its own tasks of a project plan."""

    def setUp(self):
        U = get_user_model()
        prd = Department.objects.create(id='dept-prd', code='PRD', name='Production & Manufacturing')
        nst = Department.objects.create(id='dept-nst', code='NST', name='Nesting Programming')
        self.boss = U.objects.create_superuser(username='boss', password='x', email='a@b.c')
        self.prod = U.objects.create_user(username='renish', password='x', department=prd, department_name=prd.name)
        self.nest = U.objects.create_user(username='sahid', password='x', department=nst, department_name=nst.name)
        self.plan = {'id': 'PLN-9', 'planningNumber': 'PLN-2026-0009', 'projectId': 'PRJ-9', 'status': 'in_progress',
                     'tasks': [task(1, 'Design', 'Designer & Engineering', 'completed', 100),
                               task(2, 'BOM', 'Designer & Engineering', 'completed', 100),
                               task(3, 'Nesting Program - Cutting', 'Nesting Programming', 'in_progress', 25),
                               task(4, 'Grinding', 'Production & Manufacturing'),
                               task(5, 'Bending', 'Production & Manufacturing'),
                               task(6, 'QC', 'Quality Control')]}
        self.c = APIClient()
        self.c.force_authenticate(self.boss)
        self.assertEqual(self.c.post('/api/planning-records/', self.plan, format='json').status_code, 201)

    def put_as(self, user, plan):
        c = APIClient()
        c.force_authenticate(user)
        r = c.put('/api/planning-records/PLN-9/', plan, format='json')
        self.assertEqual(r.status_code, 200)
        return r.json()

    def saved(self):
        return {t['id']: t for t in self.c.get('/api/planning-records/PLN-9/').json()['tasks']}

    def test_department_names(self):
        self.assertEqual(dept_key('Production & Manufacturing'), dept_key('Production & Shop Floor'))
        self.assertEqual(dept_key('Designer & Engineering'), dept_key('Design & Engineering'))
        self.assertNotEqual(dept_key('Nesting Programming'), dept_key('Production & Manufacturing'))
        self.assertNotEqual(dept_key('Designer & Engineering'), dept_key('Production & Manufacturing'))

    def test_production_cannot_finish_nesting_or_reopen_design(self):
        p = copy.deepcopy(self.plan)
        p['tasks'][2].update(status='completed', progressPercent=100, workDoneDetails='done')
        p['tasks'][0].update(status='in_progress', progressPercent=50)          # "Reopen" on Design
        p['tasks'][3].update(status='in_progress', progressPercent=50, workDoneDetails='half ground')
        out = self.put_as(self.prod, p)
        self.assertEqual(sorted(x['taskName'] for x in out['notAllowed']), ['Design', 'Nesting Program - Cutting'])
        t = self.saved()
        self.assertEqual((t['T3']['status'], t['T3']['progressPercent']), ('in_progress', 25))
        self.assertNotIn('workDoneDetails', t['T3'])
        self.assertEqual(t['T1']['progressPercent'], 100)
        self.assertEqual((t['T4']['status'], t['T4']['progressPercent'], t['T4']['workDoneDetails']), ('in_progress', 50, 'half ground'))
        self.assertEqual(out['completedTasks'], 2)

    def test_own_department_and_next_task_started(self):
        p = copy.deepcopy(self.plan)
        p['tasks'][2].update(status='completed', progressPercent=100)
        p['tasks'][3].update(status='in_progress', progressPercent=25)          # the next task is started for them
        out = self.put_as(self.nest, p)
        self.assertNotIn('notAllowed', out)
        t = self.saved()
        self.assertEqual(t['T3']['progressPercent'], 100)
        self.assertEqual((t['T4']['status'], t['T4']['progressPercent']), ('in_progress', 25))

    def test_nesting_cannot_move_production_further(self):
        p = copy.deepcopy(self.plan)
        p['tasks'][4].update(status='completed', progressPercent=100)
        out = self.put_as(self.nest, p)
        self.assertEqual([x['taskName'] for x in out['notAllowed']], ['Bending'])
        self.assertEqual(self.saved()['T5']['status'], 'pending')

    def test_stale_copy_does_not_undo_other_work(self):
        p = copy.deepcopy(self.plan)
        p['tasks'][2].update(status='completed', progressPercent=100)
        self.put_as(self.nest, p)
        stale = copy.deepcopy(self.plan)                                       # production still holds nesting at 25 %
        stale['tasks'][3].update(status='in_progress', progressPercent=75)
        self.put_as(self.prod, stale)
        t = self.saved()
        self.assertEqual(t['T3']['progressPercent'], 100)
        self.assertEqual(t['T4']['progressPercent'], 75)

    def test_admin_updates_everything_and_plan_layout_stays_open(self):
        p = copy.deepcopy(self.plan)
        p['tasks'][0].update(status='in_progress', progressPercent=50)
        self.assertNotIn('notAllowed', self.put_as(self.boss, p))
        self.assertEqual(self.saved()['T1']['progressPercent'], 50)
        q = copy.deepcopy(p)
        q['tasks'][0]['endDate'] = '2026-12-20'                                # dates / team are not progress
        q['tasks'].append(task(7, 'Painting', 'Production & Manufacturing'))
        self.assertNotIn('notAllowed', self.put_as(self.nest, q))
        t = self.saved()
        self.assertEqual(t['T1']['endDate'], '2026-12-20')
        self.assertIn('T7', t)
