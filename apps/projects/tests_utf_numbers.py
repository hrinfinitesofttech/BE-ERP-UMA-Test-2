import importlib

from django.apps import apps as django_apps
from django.test import TestCase

from apps.core.models import NumberingSetting
from apps.designer.models import DesignJob
from apps.projects.models import ProjectJobMaster, ProjectPlanningRecordStore

migration = importlib.import_module('apps.projects.migrations.0012_project_numbers_to_utf')


def project(number, **kw):
    return ProjectJobMaster.objects.create(id=number, project_number=number, job_number=number.replace('PRJ', 'JOB'),
                                           customer_id='C1', customer_name='Shital Industry', product_name='Tank',
                                           start_date='2026-12-01', target_delivery_date='2027-01-20', **kw)


class ProjectNumbersToUtfTests(TestCase):
    """Old PRJ numbers become UTF numbers everywhere."""

    def test_every_place_gets_the_utf_number(self):
        project('PRJ-2026-0810')
        project('PRJ-26-0005')
        project('PRJ-2026-0050')
        DesignJob.objects.create(id='DES-PRJ-2026-0810-1', design_job_number='DES-PRJ-2026-0810-1',
                                 project_id='PRJ-2026-0810', customer_id='C1', customer_name='Shital Industry',
                                 product_name='Tank', delivery_date='2027-01-20', drawing_title='Shell',
                                 remarks='for (PRJ-2026-0810)')
        ProjectPlanningRecordStore.objects.create(id='PLN-1', project_id='PRJ-26-0005',
                                                  data={'projectNumber': 'PRJ-26-0005', 'tasks': [{'note': 'PRJ-2026-0050 ok'}]})
        NumberingSetting.objects.update_or_create(doc_type='project', defaults={
            'id': 'num-7', 'module': 'Project', 'prefix': 'UTF-{YY}-', 'digit_count': 3, 'current_number': 0, 'sample_preview': ''})

        migration.forwards(django_apps, None)

        numbers = sorted(ProjectJobMaster.objects.values_list('project_number', flat=True))
        self.assertEqual(numbers, ['UTF-26-005', 'UTF-26-050', 'UTF-26-810'])
        self.assertEqual(sorted(ProjectJobMaster.objects.values_list('id', flat=True)), numbers)
        p = ProjectJobMaster.objects.get(project_number='UTF-26-810')
        self.assertEqual(p.linked_records['oldProjectNumber'], 'PRJ-2026-0810')
        self.assertEqual(p.job_number, 'JOB-2026-0810')            # job numbers stay
        job = DesignJob.objects.get()
        self.assertEqual((job.id, job.design_job_number, job.project_id, job.remarks),
                         ('DES-UTF-26-810-1', 'DES-UTF-26-810-1', 'UTF-26-810', 'for (UTF-26-810)'))
        plan = ProjectPlanningRecordStore.objects.get()
        self.assertEqual((plan.project_id, plan.data['projectNumber'], plan.data['tasks'][0]['note']),
                         ('UTF-26-005', 'UTF-26-005', 'UTF-26-050 ok'))
        # the next project continues after the highest UTF number
        self.assertEqual(NumberingSetting.objects.get(doc_type='project').generate_next_number(), 'UTF-26-811')

    def test_two_old_numbers_never_share_one_utf_number(self):
        project('PRJ-26-0012')
        project('PRJ-2026-0012')
        migration.forwards(django_apps, None)
        self.assertEqual(sorted(ProjectJobMaster.objects.values_list('project_number', flat=True)), ['UTF-26-012', 'UTF-26-013'])
