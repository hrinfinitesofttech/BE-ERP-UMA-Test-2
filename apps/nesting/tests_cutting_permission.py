from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from .models import NestingJob, NestingTask

U = get_user_model()


class CuttingPermissionTests(APITestCase):
    def setUp(self):
        self.admin = U.objects.create_superuser(username='pankaj', password='x', email='a@b.c')
        self.operator = U.objects.create_user(id='N1', username='op', password='x', department_name='Nesting', role_type='employee')
        self.jobs = [NestingJob.objects.create(product_name=n) for n in ('Tank', 'Duct')]
        self.tasks = [NestingTask.objects.create(job=j, part_name='Shell', required_qty=2) for j in self.jobs]

    def ask(self, job):
        return self.client.post('/api/nesting/cutting-permissions/', {'jobId': job.id, 'machine': 'Laser-1'}, format='json')

    def cut(self, task, qty):
        return self.client.post(f'/api/nesting/tasks/{task.id}/log-cutting/', {'qty': qty}, format='json')

    def act(self, permit, what):
        return self.client.post(f"/api/nesting/cutting-permissions/{permit}/{what}/", {}, format='json')

    def test_cutting_needs_permission_and_one_job_runs_at_a_time(self):
        self.client.force_authenticate(self.operator)
        self.assertEqual(self.cut(self.tasks[0], 1).status_code, 403)
        first = self.ask(self.jobs[0]).json()['id']
        second = self.ask(self.jobs[1]).json()['id']
        self.assertEqual(self.ask(self.jobs[0]).status_code, 400)           # already asked
        self.assertEqual(self.act(first, 'approve').status_code, 403)       # operator cannot approve

        self.client.force_authenticate(self.admin)
        self.assertEqual(self.act(first, 'approve').status_code, 200)
        self.assertEqual(self.act(second, 'approve').status_code, 400)      # machine is busy

        self.client.force_authenticate(self.operator)
        self.assertEqual(self.cut(self.tasks[0], 1).status_code, 200)
        self.assertEqual(self.cut(self.tasks[1], 1).status_code, 403)
        self.assertEqual(self.cut(self.tasks[0], 1).status_code, 200)       # last part: finishes by itself

        self.client.force_authenticate(self.admin)
        self.assertEqual(self.act(second, 'approve').status_code, 200)      # machine is free again
