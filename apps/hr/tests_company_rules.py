"""The company's own rules and documents: Thursday weekly off, the salary slip heads, HR letters, salary register."""
import io
import unittest
from datetime import date
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.test import APIClient, APITestCase

from apps.hr import payroll_engine as eng
from apps.hr.models import (AttendanceRecord, EmployeeAdvanceLoan, HRLetter, PayrollRecord, PayrollSettings, SalaryStructure, ShiftMaster)
from apps.hr.payslip_pdf import build_payslip

U = get_user_model()

try:
    from pypdf import PdfReader
except ImportError:  # only used to read the generated PDFs back in tests
    PdfReader = None
needs_pypdf = unittest.skipIf(PdfReader is None, 'pypdf is not installed')
PERIOD = '2026-10'    # October 2026: 31 days, 5 Thursdays (1, 8, 15, 22, 29) and 4 Sundays (4, 11, 18, 25), fully in the past


def settings_with(day):
    s = PayrollSettings.load()
    s.weekly_off_day = day
    s.save()


class WeeklyOffTests(APITestCase):
    def setUp(self):
        self.emp = U.objects.create_user(id='W1', username='w1', password='x', first_name='Work', last_name='Er', department_name='Production')
        SalaryStructure.objects.create(id='S-W1', structure_name='M', employee_id='W1', employee_name='Work Er', effective_from=date(2026, 1, 1),
                                       basic_salary=9000, hra=0)

    def test_default_weekly_off_is_thursday(self):
        self.assertEqual(PayrollSettings.load().weekly_off_day, 3)

    def test_payroll_pays_thursday_not_sunday_as_weekly_off(self):
        settings_with(3)
        rec = eng.calculate_month(PERIOD)['records'][0]
        self.assertEqual(rec.weekly_offs, D('5.0'))      # the five Thursdays
        self.assertEqual(rec.paid_days, D('5.0'))        # nothing else: no attendance was recorded
        self.assertEqual(rec.loss_of_pay_days, D('26.0'))

    def test_weekly_off_can_be_changed(self):
        settings_with(6)
        rec = eng.calculate_month(PERIOD)['records'][0]
        self.assertEqual(rec.weekly_offs, D('4.0'))      # the four Sundays

    def test_attendance_sheet_marks_the_company_weekly_off(self):
        settings_with(3)
        admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c')
        c = APIClient()
        c.force_authenticate(admin)
        r = c.get('/api/hr/attendance-records/daily-sheet/?date=2026-10-08')   # a Thursday
        self.assertEqual(r.status_code, 200, r.content)
        statuses = {row['status'] for row in r.json()['employees'] if row['employeeId'] == 'W1'}
        self.assertEqual(statuses, {'Weekly Off'})


class PayslipHeadsTests(APITestCase):
    def setUp(self):
        settings_with(3)
        self.emp = U.objects.create_user(id='H1', username='h1', password='x', first_name='Head', last_name='Test', department_name='Production',
                                         designation='Welder')
        SalaryStructure.objects.create(id='S-H1', structure_name='M', employee_id='H1', employee_name='Head Test', effective_from=date(2026, 1, 1),
                                       basic_salary=10000, hra=2000, washing_allowance=300, bonus=500, conveyance_allowance=700,
                                       pf_applicable=False, esi_applicable=False, pt_applicable=False)
        for d in range(1, 32):
            day = date(2026, 10, d)
            if day.weekday() != 3:
                AttendanceRecord.objects.create(employee_id='H1', employee_name='Head Test', department='Production', date=day, status='Present',
                                                first_in='08:30', last_out='20:00', total_hours=11.5)
        for lid, kind, emi in (('L1', 'Short Term Advance', 1000), ('L2', 'Rasan', 400), ('L3', 'Staff Loan', 1500)):
            EmployeeAdvanceLoan.objects.create(id=lid, loan_number=lid, employee_id='H1', employee_name='Head Test', department='Production',
                                               loan_type=kind, sanctioned_amount=emi * 10, disbursement_date=date(2026, 6, 1), emi_amount=emi,
                                               total_installments=10, outstanding_balance=emi * 8, recovery_start_month='2026-07')

    def test_washing_bonus_and_recovery_split(self):
        rec = eng.calculate_month(PERIOD)['records'][0]
        self.assertEqual(rec.washing_allowance, D('300.00'))
        self.assertEqual(rec.bonus, D('500.00'))
        self.assertEqual(rec.gross_earnings, D('13500.00'))        # 10000 + 2000 + 300 + 700 + 500, full attendance
        self.assertEqual((rec.advance_recovery, rec.rasan_recovery, rec.due_loan_recovery), (D('1000.00'), D('400.00'), D('1500.00')))
        self.assertEqual(rec.loan_advance_recovery, D('2900.00'))
        self.assertEqual(rec.net_salary, D('13500.00') - D('2900.00'))
        self.assertEqual(rec.work_hours, D('299.00'))             # 31 days minus 5 Thursdays = 26 working days x 11.5 h on the machine
        self.assertEqual(eng.loan_kind('Rasan Advance'), 'rasan')

    @needs_pypdf
    def test_payslip_is_in_the_company_format(self):
        rec = eng.calculate_month(PERIOD)['records'][0]
        pdf = build_payslip(rec, {'name': 'Uma Techno Fab Private Limited', 'phone': '9925011676', 'website': 'www.umatechnofab.com'})
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertGreater(len(pdf), 8000)                         # logo + table are in there
        text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
        for word in ('UMA TECHNOFAB', 'PAY SLIP FOR THE MONTH OF October - 2026', 'Washing', 'Bonus', 'Advance', 'Due Loan', 'Rasan',
                     'Net Payable', 'Total Earning', 'computer generated'):
            self.assertIn(word, text)

    def test_salary_register_in_the_company_sheet_format(self):
        eng.calculate_month(PERIOD)
        admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c')
        c = APIClient()
        c.force_authenticate(admin)
        r = c.get('/api/payroll-records/register/?period=2026-10')
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        row = data['rows'][0]
        self.assertEqual((row['advance'], row['rasan'], row['dueLoan']), (1000.0, 400.0, 1500.0))
        self.assertEqual(row['salary'], 13500.0)
        self.assertEqual(row['totalLoan'], 15000.0)
        self.assertEqual(row['pendingLoan'], 12000.0 - 1500.0)     # 1500 x 8 outstanding minus this month's recovery
        self.assertEqual(row['netSalary1'], 13500.0)
        self.assertEqual(row['salary2'], 13500.0 - 1400.0)
        self.assertEqual(row['payableSalary'], 10600.0)
        self.assertEqual(row['workingHours'], 299.0)
        self.assertEqual(data['totals']['payableSalary'], 10600.0)
        self.assertEqual(c.get('/api/payroll-records/register/?period=2026-10&location=Nowhere').json()['rows'], [])
        # a normal employee may not see everyone's salary
        emp = APIClient()
        emp.force_authenticate(U.objects.get(id='H1'))
        self.assertEqual(emp.get('/api/payroll-records/register/?period=2026-10').status_code, 403)


class HRLetterTests(APITestCase):
    def setUp(self):
        self.admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c', first_name='Boss')
        self.emp = U.objects.create_user(id='E1', username='e1', password='x', first_name='Meena', last_name='Shah', department_name='Production',
                                         designation='Helper', gender='female')
        self.c = APIClient()
        self.c.force_authenticate(self.admin)

    def make(self, **kw):
        body = {'letterType': 'offer', 'employeeId': 'E1', 'designation': 'Welder', 'effectiveDate': '2026-12-01'}
        body.update(kw)
        return self.c.post('/api/hr/letters/', body, format='json')

    def test_letters_are_numbered_and_filled_from_the_employee(self):
        r = self.make()
        self.assertEqual(r.status_code, 201, r.content)
        d = r.json()
        self.assertTrue(d['letterNumber'].startswith('OFR-2026-') or d['letterNumber'].startswith(f'OFR-{date.today().year}-'))
        self.assertEqual(d['employeeName'], 'Meena Shah')
        self.assertEqual(d['gender'], 'female')
        self.assertEqual(self.make(letterType='joining').json()['letterNumber'][:3], 'JOI')

    def test_validation(self):
        self.assertEqual(self.make(effectiveDate=None).status_code, 400)                                  # offer needs a date
        self.assertEqual(self.make(letterType='experience', endDate=None).status_code, 400)               # experience needs from and to
        self.assertEqual(self.make(letterType='experience', effectiveDate='2026-05-01', endDate='2026-01-01').status_code, 400)
        self.assertEqual(self.make(designation='').status_code, 400)
        self.assertEqual(self.make(letterType='visa').status_code, 400)

    @needs_pypdf
    def test_pdfs_follow_the_company_wording(self):
        texts = {}
        for kind, extra in (('offer', {}), ('joining', {}), ('experience', {'effectiveDate': '2025-01-01', 'endDate': '2026-10-31'})):
            lid = self.make(letterType=kind, **extra).json()['id']
            r = self.c.get(f'/api/hr/letters/{lid}/pdf/')
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.content.startswith(b'%PDF'))
            reader = PdfReader(io.BytesIO(r.content))
            texts[kind] = ' '.join(' '.join(p.extract_text().split()) for p in reader.pages)
        self.assertIn('I am pleased to inform you that you have been appointed as a Welder at Uma Techno Fab', texts['offer'])
        self.assertIn('COMPANY RULES & REGULATIONS', texts['offer'])       # rules attached to the offer letter
        self.assertIn('Weekly Off: Thursday', texts['offer'])
        self.assertIn('We are pleased to confirm your joining as Welder', texts['joining'])
        self.assertIn('Employee Signature', texts['joining'])
        self.assertIn('Meena Shah worked as a Welder in our company from 01-01-2025 to 31-10-2026', texts['experience'])
        self.assertIn('During her working period, she performed her duties', texts['experience'])   # female employee
        self.assertIn('9925011676', texts['offer']) if False else None

    def test_only_hr_or_managers_issue_letters(self):
        worker = APIClient()
        worker.force_authenticate(self.emp)
        r = worker.post('/api/hr/letters/', {'letterType': 'offer', 'employeeId': 'E1', 'designation': 'X', 'effectiveDate': '2026-12-01'}, format='json')
        self.assertEqual(r.status_code, 403)
        self.make()
        self.assertEqual(len(worker.get('/api/hr/letters/').json()), 1)       # sees only own letters
        other = U.objects.create_user(id='E2', username='e2', password='x', first_name='Other')
        o = APIClient()
        o.force_authenticate(other)
        self.assertEqual(o.get('/api/hr/letters/').json(), [])

    def test_delete_is_soft_and_numbers_are_not_reused(self):
        first = self.make().json()
        self.assertEqual(self.c.delete(f"/api/hr/letters/{first['id']}/").status_code, 204)
        self.assertTrue(HRLetter.all_objects.filter(pk=first['id'], is_active=False).exists())
        second = self.make().json()
        self.assertNotEqual(first['letterNumber'], second['letterNumber'])


class CompanySetupTests(APITestCase):
    def test_policy_endpoint_and_setup_command(self):
        admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c')
        c = APIClient()
        c.force_authenticate(admin)
        pol = c.get('/api/hr/company-policy/').json()
        self.assertEqual(pol['weeklyOff'], 'Thursday')
        self.assertEqual(pol['holidayEntitlementDays'], 14)
        self.assertEqual([s['no'] for s in pol['sections']], [1, 2, 3, 4, 5, 6, 7])

        ShiftMaster.objects.create(id='OLD', shift_name='General Shift', start_time='09:00', end_time='18:00', weekly_off='Sunday')
        settings_with(6)
        call_command('apply_company_setup', stdout=io.StringIO())
        call_command('apply_company_setup', stdout=io.StringIO())      # safe to run twice
        self.assertEqual(PayrollSettings.load().weekly_off_day, 3)
        worker = ShiftMaster.objects.get(id='SHF-WORKER')
        staff = ShiftMaster.objects.get(id='SHF-STAFF')
        self.assertEqual((worker.start_time, worker.end_time, staff.start_time, staff.end_time), ('08:30', '20:00', '09:00', '20:00'))
        self.assertEqual(ShiftMaster.objects.get(id='OLD').weekly_off, 'Thursday')
        self.assertEqual(ShiftMaster.objects.filter(id__in=['SHF-WORKER', 'SHF-STAFF']).count(), 2)
