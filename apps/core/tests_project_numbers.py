from datetime import date
from importlib import import_module
from unittest import mock

from django.apps import apps as django_apps
from django.test import TestCase

from apps.core.models import NumberingSetting
from apps.designer.views import project_ref_for_job

to_utf = import_module('apps.core.migrations.0007_project_numbers_utf').to_utf


class ProjectNumberTests(TestCase):
    def test_project_setting_becomes_utf_and_numbers_follow_the_year(self):
        NumberingSetting.objects.filter(doc_type='project').delete()
        NumberingSetting.objects.create(id='num-7', module='Project', doc_type='project', prefix='PRJ-2026-',
                                        current_number=49, digit_count=4)
        to_utf(django_apps, None)
        s = NumberingSetting.objects.get(doc_type='project')
        with mock.patch('apps.core.models.date') as d:
            d.today.return_value = date(2026, 12, 15)
            self.assertEqual(s.generate_next_number(), 'UTF-26-001')
            self.assertEqual(s.generate_next_number(), 'UTF-26-002')
            # a counter set by hand on Settings > Numbering is followed
            s.current_number = 10
            self.assertEqual(s.generate_next_number(), 'UTF-26-011')
            # a new year starts again at 1
            d.today.return_value = date(2027, 1, 2)
            self.assertEqual(s.generate_next_number(), 'UTF-27-001')

    def test_prefix_without_year_is_unchanged(self):
        s = NumberingSetting(id='x', module='CRM', doc_type='quotation_x', prefix='QT-2026-', current_number=5, digit_count=4)
        self.assertEqual(s.generate_next_number(increment=False), 'QT-2026-0005')

    def test_design_jobs_find_utf_projects(self):
        self.assertEqual(project_ref_for_job('DES-UTF-26-011-1'), 'UTF-26-011')
        self.assertEqual(project_ref_for_job('DES-2026-0900', 'From Project Planning (UTF-26-011)'), 'UTF-26-011')
        self.assertEqual(project_ref_for_job('DES-PRJ-2026-0803-1'), 'PRJ-2026-0803')
