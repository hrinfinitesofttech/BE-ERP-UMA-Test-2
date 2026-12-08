"""Daily-wage sheet: hours from punches, overtime after shift end, kharchi, payment."""
from datetime import date

from rest_framework.test import APITestCase

from apps.authentication.models import User

from .models import AttendanceRecord, WagePayment, WageSettings
from .wage_sheet import day_time, shift_of

MONTH = '2026-03'


class WageMathTests(APITestCase):
    def day(self, came, left):
        settings = WageSettings.load()
        return day_time(came, left, shift_of(settings), settings)

    def test_full_day_is_eleven_hours(self):
        self.assertEqual(shift_of(WageSettings.load())[2], 660)
        self.assertEqual(self.day('08:30', '20:00'), (660, 0))

    def test_overtime_after_eight(self):
        self.assertEqual(self.day('08:30', '22:00'), (660, 120))

    def test_early_and_grace_arrival_count_from_shift_start(self):
        self.assertEqual(self.day('08:02', '20:00'), (660, 0))
        self.assertEqual(self.day('08:45', '20:00'), (660, 0))
        self.assertEqual(self.day('09:00', '20:00'), (630, 0))

    def test_leaving_early_short_day_past_midnight_and_missing(self):
        self.assertEqual(self.day('08:30', '18:00'), (540, 0))
        self.assertEqual(self.day('08:30', '12:30'), (240, 0))     # no break on a short day
        self.assertEqual(self.day('08:30', '01:00'), (660, 300))
        self.assertIsNone(self.day('08:30', ''))


class WageSheetTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username='boss', password='x', id='U-BOSS', is_superuser=True)
        self.worker = User.objects.create_user(username='ramesh', password='x', id='U-W1', first_name='Ramesh')
        self.client.force_authenticate(self.admin)

    def punch(self, day, came='08:30', left='20:00'):
        AttendanceRecord.objects.create(employee_id='U-W1', employee_name='Ramesh', date=date(2026, 3, day),
                                        check_in=came, check_out=left, status='Present')

    def post(self, path, data):
        return self.client.post(f'/api/hr/wage-sheet/{path}', data, format='json')

    def row(self, month=MONTH):
        response = self.client.get(f'/api/hr/wage-sheet/?month={month}')
        self.assertEqual(response.status_code, 200, response.content)
        return next(r for r in response.json()['rows'] if r['employeeId'] == 'U-W1')

    def rate(self, amount=660):
        self.assertEqual(self.post('rates/', {'rows': [{'employeeId': 'U-W1', 'dailyRate': amount}]}).status_code, 200)

    def advance(self, amount, month=MONTH, kind='kharchi'):
        return self.post('advances/', {'month': month, 'date': f'{month}-22', 'kind': kind,
                                       'rows': [{'employeeId': 'U-W1', 'amount': amount}]})

    def test_sheet_pays_hours_and_takes_off_kharchi(self):
        self.rate(660)                       # 60 an hour
        self.punch(2)
        self.punch(3, left='22:00')
        self.assertEqual(self.advance(500).status_code, 201)
        row = self.row()
        self.assertEqual((row['presentDays'], row['normalHours'], row['otHours'], row['totalHours']), (2, 22, 2, 24))
        self.assertEqual((row['normalPay'], row['otPay'], row['gross'], row['kharchi'], row['net']), (1320, 120, 1440, 500, 940))

    def test_kharchi_limit_per_month(self):
        self.assertEqual(self.advance(2500).status_code, 201)
        response = self.advance(600)
        self.assertEqual(response.status_code, 400)
        self.assertIn('limit', response.json()['error'])
        self.assertEqual(self.advance(500).status_code, 201)

    def test_paid_month_is_locked_and_extra_kharchi_carries_forward(self):
        self.rate(660)
        self.punch(2)
        self.advance(1000)
        self.assertEqual(self.post('pay/', {'month': MONTH, 'employeeIds': ['U-W1']}).status_code, 200)
        payment = WagePayment.objects.get()
        self.assertEqual((payment.amount_paid, payment.balance), (0, -340))
        self.rate(900)
        self.assertEqual(self.row()['gross'], 660)                      # paid figures do not move
        self.assertEqual(self.advance(100).status_code, 400)
        self.assertEqual(self.row('2026-04')['carried'], -340)
        self.assertEqual(self.post('unpay/', {'month': MONTH, 'employeeId': 'U-W1'}).status_code, 200)
        self.assertEqual(self.row()['gross'], 900)

    def test_missing_punch_blocks_payment_until_corrected(self):
        self.rate(660)
        self.punch(2, left='')
        self.assertEqual(self.row()['missingDays'], ['2026-03-02'])
        self.assertEqual(self.post('pay/', {'month': MONTH, 'employeeIds': ['U-W1']}).status_code, 400)
        response = self.post('correct-day/', {'employeeId': 'U-W1', 'date': '2026-03-02', 'checkIn': '08:30', 'checkOut': '20:00'})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.row()['gross'], 660)
        self.assertTrue(AttendanceRecord.objects.get().is_manually_approved)

    def test_own_timing(self):
        self.post('rates/', {'rows': [{'employeeId': 'U-W1', 'dailyRate': 550, 'shiftStart': '09:00', 'shiftEnd': '18:00'}]})
        self.punch(2, '09:00', '19:00')
        row = self.row()
        self.assertEqual((row['shiftHours'], row['normalHours'], row['otHours']), (8.5, 8.5, 1))

    def test_employee_detail_and_settings(self):
        self.punch(2)
        detail = self.client.get(f'/api/hr/wage-sheet/employee/U-W1/?month={MONTH}').json()
        self.assertEqual(len(detail['rows'][0]['days']), 1)
        response = self.post('settings/', {'shiftStart': '08:30', 'shiftEnd': '20:00', 'breakMinutes': 60, 'graceMinutes': 15,
                                           'otMultiplier': 1.5, 'otBlockMinutes': 30, 'kharchiDay': 22, 'kharchiLimit': 3000})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.row()['normalHours'], 10.5)

    def test_only_admin(self):
        self.client.force_authenticate(self.worker)
        self.assertEqual(self.client.get('/api/hr/wage-sheet/').status_code, 403)
        self.assertEqual(self.advance(100).status_code, 403)
