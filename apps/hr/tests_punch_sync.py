import json
from datetime import date, timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.authentication.models import User
from apps.hr import punch_sync
from apps.hr.models import AttendanceRecord, BiometricEmployeeMapping, PunchLog, PunchMachineConfig

DAY = date(2026, 11, 5)


def row(code, first, last, name='NAGJI BHAI', **extra):
    return {'Empcode': code, 'Name': name, 'DateString': '05/11/2026', 'INTime': first, 'OUTTime': last,
            'WorkTime': '07:40', 'OverTime': '00:00', 'Late_In': '00:00', 'Erl_Out': '00:00', 'Status': 'P',
            'Remark': '--', **extra}


def punch(code, hhmm, name='NAGJI BHAI'):
    return {'Empcode': code, 'Name': name, 'PunchDate': f'05/11/2026 {hhmm}:00', 'M_Flag': None}


class PunchSyncTests(TestCase):
    def setUp(self):
        self.config = PunchMachineConfig.objects.create(corporate_id='UMA', username='UMA', password='x')

    def apply(self, inout, punches, **kw):
        return punch_sync.apply(self.config, DAY, DAY, inout, punches, **kw)

    def day(self, emp='EMP-0001'):
        return AttendanceRecord.objects.get(employee_id=emp, date=DAY)

    def test_sends_basic_auth(self):
        self.assertTrue(self.config.get_auth_header()['Authorization'].startswith('Basic '))

    def test_demo_account_is_not_preferred(self):
        PunchMachineConfig.objects.create(corporate_id='support')
        self.assertEqual(punch_sync.active_config().corporate_id, 'UMA')

    def test_creates_employee_and_keeps_local_times_then_updates_out(self):
        self.apply([row('0001', '08:40', '--:--')], [punch('0001', '08:40')])
        user = User.objects.get(id='EMP-0001')
        self.assertFalse(user.has_usable_password())
        self.assertEqual((self.day().first_in, self.day().last_out), ('08:40', ''))
        self.apply([row('0001', '08:40', '17:02')], [punch('0001', '08:40'), punch('0001', '17:02')])
        self.assertEqual((self.day().first_in, self.day().last_out), ('08:40', '17:02'))
        self.assertEqual(PunchLog.objects.count(), 2)
        self.assertEqual(timezone.localtime(PunchLog.objects.last().punch_datetime).strftime('%H:%M'), '08:40')

    def test_running_twice_changes_nothing(self):
        data = ([row('0001', '08:40', '17:02')], [punch('0001', '08:40'), punch('0001', '17:02')])
        self.apply(*data)
        again = self.apply(*data)
        self.assertEqual((again['new_logs_saved'], again['attendance_processed'], again['employees_created']), (0, 0, 0))

    def test_never_matches_lookalike_employee_id(self):
        User.objects.create(id='EMP-002', username='ketan', first_name='Ketan')
        self.apply([row('0002', '08:30', '17:00', name='GAURAV PATEL')], [])
        self.assertFalse(AttendanceRecord.objects.filter(employee_id='EMP-002').exists())
        self.assertEqual(BiometricEmployeeMapping.objects.get(machine_emp_code='0002').employee_id, 'EMP-0002')

    def test_status_and_absent(self):
        self.apply([row('0001', '08:50', '13:00', Status='P/2'), row('0002', '09:00', '17:00', Late_In='00:30'),
                    row('0003', '--:--', '--:--', Status='A')], [])
        self.assertEqual(self.day().status, 'Half Day')
        self.assertEqual(self.day('EMP-0002').status, 'Late')
        self.assertFalse(AttendanceRecord.objects.filter(employee_id='EMP-0003').exists())

    def test_hand_correction_survives_sync(self):
        self.apply([row('0001', '08:40', '--:--')], [])
        AttendanceRecord.objects.filter(employee_id='EMP-0001').update(last_out='19:00', is_manually_approved=True)
        self.apply([row('0001', '08:40', '17:00')], [])
        self.assertEqual(self.day().last_out, '19:00')

    def test_clean_removes_invented_rows_only_when_asked(self):
        boss = User.objects.create(id='EMP-000', username='admin')
        AttendanceRecord.objects.create(employee_id=boss.id, employee_name='x', department='', date=DAY,
                                        check_in='09:11', check_out='18:02', source='Punch Machine')
        PunchLog.objects.create(emp_code=boss.id, punch_datetime=punch_sync._punch_datetime('05/11/2026 09:11'))
        data = ([row('0001', '08:40', '17:00')], [punch('0001', '08:40')])
        self.apply(*data)
        self.assertTrue(AttendanceRecord.objects.filter(employee_id=boss.id).exists())
        res = self.apply(*data, clean=True)
        self.assertEqual((res['removed_logs'], res['removed_attendance']), (1, 1))
        self.assertTrue(AttendanceRecord.objects.filter(employee_id='EMP-0001').exists())

    def test_clean_keeps_history_of_someone_removed_from_the_machine(self):
        gone = User.objects.create(id='EMP-246', username='gone')
        AttendanceRecord.objects.create(employee_id=gone.id, employee_name='x', department='', date=DAY,
                                        check_in='08:28', check_out='19:30', source=punch_sync.SOURCE)
        PunchLog.objects.create(emp_code='246', punch_datetime=punch_sync._punch_datetime('05/11/2026 08:28'))
        res = self.apply([row('0001', '08:40', '17:00')], [punch('0001', '08:40')], clean=True)
        self.assertEqual((res['removed_logs'], res['removed_attendance']), (0, 0))

    def test_night_out_punch_is_not_a_new_day_of_attendance(self):
        self.apply([row('0001', '--:--', '--:--')], [punch('0001', '00:30')])
        self.assertFalse(AttendanceRecord.objects.exists())

    def test_dry_run_saves_nothing(self):
        res = self.apply([row('0001', '08:40', '17:00')], [punch('0001', '08:40')], dry_run=True)
        self.assertEqual(res['attendance_processed'], 1)
        self.assertFalse(PunchLog.objects.exists() or AttendanceRecord.objects.exists() or User.objects.filter(id='EMP-0001').exists())

    def test_unreachable_machine_invents_nothing(self):
        User.objects.create(id='EMP-000', username='admin')
        with mock.patch('urllib.request.urlopen', side_effect=OSError('blocked')):
            res = punch_sync.sync(self.config)
        self.assertFalse(res['success'])
        self.assertFalse(PunchLog.objects.exists() or AttendanceRecord.objects.exists())

    def test_office_agent_push(self):
        admin = User.objects.create(id='EMP-ADM', username='boss', role_type='super_admin', is_superuser=True)
        client = APIClient()
        client.force_authenticate(admin)
        payload = {'from_date': DAY.isoformat(), 'to_date': DAY.isoformat(),
                   'inout': [row('0001', '08:40', '17:00')], 'punches': [punch('0001', '08:40')]}
        res = client.post('/api/hr/punch-machine/sync/', {'action': 'push', 'payload': json.dumps(payload)}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(self.day().first_in, '08:40')
        AttendanceRecord.objects.create(employee_id=admin.id, employee_name='x', department='', date=DAY,
                                        check_in='09:11', source='Punch Machine')
        res = client.post('/api/hr/punch-machine/sync/',
                          {'action': 'push', 'payload': json.dumps(payload), 'clean': True}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(AttendanceRecord.objects.filter(employee_id=admin.id).exists())

    def test_attendance_sheet_is_about_the_people_on_the_machine(self):
        admin = User.objects.create(id='EMP-ADM', username='boss', role_type='super_admin', is_superuser=True)
        User.objects.create(id='DEMO-101', username='demo')
        client = APIClient()
        client.force_authenticate(admin)
        today = timezone.localdate()
        rows = [row('0001', '08:40', '--:--', DateString=today.strftime('%d/%m/%Y')),
                row('0002', '--:--', '--:--', name='B', Status='A', DateString=today.strftime('%d/%m/%Y'))]
        before = client.get('/api/attendance-records/daily-sheet/', {'date': today.isoformat()}).json()
        self.assertEqual(before['totalEmployees'], 1)  # no machine list yet: everybody except company admins
        punch_sync.apply(self.config, today, today, rows, [])
        sheet = client.get('/api/attendance-records/daily-sheet/', {'date': today.isoformat()}).json()
        self.assertEqual(sorted(e['employeeId'] for e in sheet['employees']), ['EMP-0001', 'EMP-0002'])
        month = client.get('/api/attendance-records/monthly-sheet/', {'month_year': today.strftime('%Y-%m')}).json()
        self.assertEqual(month['totalEmployees'], 2)
