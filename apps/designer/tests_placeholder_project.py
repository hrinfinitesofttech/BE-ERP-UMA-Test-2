from importlib import import_module

from django.apps import apps as django_apps
from django.test import TestCase

from apps.designer.models import DesignJob
from apps.designer.views import project_for_new_job, project_ref_for_job
from apps.projects.models import ProjectJobMaster

move = import_module('apps.designer.migrations.0013_jobs_out_of_placeholder_project')


def make_project(pid):
    return ProjectJobMaster.objects.create(
        id=pid, project_number=pid, job_number='JOB-' + pid[-4:], customer_id='C-9', customer_name='Shital Industry',
        product_name='Tank', start_date='2026-12-01', target_delivery_date='2026-12-31',
    )


def make_job(jid, remarks='', project='PRJ-2026-0001'):
    return DesignJob.objects.create(
        id=jid, design_job_number=jid, project_id=project, customer_id='CUST-001', customer_name='Customer',
        product_name='Custom Equipment', delivery_date='2026-12-31', created_date='2026-12-01', remarks=remarks,
    )


class PlaceholderProjectTests(TestCase):
    def test_project_read_from_number_or_note(self):
        self.assertEqual(project_ref_for_job('DES-PRJ-2026-0803-1'), 'PRJ-2026-0803')
        self.assertEqual(project_ref_for_job('DES-2026-0042', 'Auto-created from Project Planning (PRJ-2026-0056) | done'), 'PRJ-2026-0056')
        self.assertEqual(project_ref_for_job('DES-2026-0810', ''), '')

    def test_new_job_takes_the_real_project(self):
        make_project('PRJ-2026-0803')
        f = project_for_new_job('DES-PRJ-2026-0803-1', {})
        self.assertEqual((f['project_id'], f['customer_name'], f['product_name'], f['job_number']),
                         ('PRJ-2026-0803', 'Shital Industry', 'Tank', 'JOB-0803'))
        # what the screen sent wins
        self.assertEqual(project_for_new_job('DES-2026-0001', {'projectId': 'PRJ-2026-0803', 'customerName': 'X'})['customer_name'], 'X')
        # nothing known: the old fallback
        self.assertEqual(project_for_new_job('DES-2026-0810', {})['project_id'], 'PRJ-2026-0001')

    def test_saved_jobs_are_moved_to_their_project(self):
        make_project('PRJ-2026-0803')
        make_project('PRJ-2026-0056')
        make_job('DES-PRJ-2026-0803-1')
        make_job('DES-2026-0042', 'Auto-created from Project Planning (PRJ-2026-0056)')
        make_job('DES-2026-0810')
        j = make_job('DES-2026-0050', 'From Project Planning (PRJ-2026-0056)')
        j.customer_name = 'Typed by hand'
        j.save()
        move.move_jobs(django_apps, None)
        got = {x.id: (x.project_id, x.customer_name, x.product_name) for x in DesignJob.objects.all()}
        self.assertEqual(got['DES-PRJ-2026-0803-1'], ('PRJ-2026-0803', 'Shital Industry', 'Tank'))
        self.assertEqual(got['DES-2026-0042'], ('PRJ-2026-0056', 'Shital Industry', 'Tank'))
        self.assertEqual(got['DES-2026-0810'], ('PRJ-2026-0001', 'Customer', 'Custom Equipment'))
        self.assertEqual(got['DES-2026-0050'][1], 'Typed by hand')
