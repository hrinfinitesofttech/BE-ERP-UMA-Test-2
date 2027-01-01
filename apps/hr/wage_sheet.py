"""
Monthly wage sheet from the punch machine.

    one day's pay    = daily rate  (for the full shift, e.g. 08:30 - 20:00 less 30 min break = 11 hours)
    one hour's pay   = daily rate / shift hours            e.g. 600 / 11
    normal time      = time worked between shift start and shift end, less the break
    overtime         = time worked after shift end         e.g. out at 22:00 = 2 hours
    to be paid       = normal pay + overtime pay - kharchi - other deductions + other additions + last month's balance
"""
import calendar
from collections import defaultdict
from datetime import date, datetime

from django.db import transaction
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.models import User
from apps.core.rbac_permissions import is_admin

from .models import AttendanceRecord, WageAdvance, WagePayment, WageProfile, WageSettings

LONG_DAY = 300          # the break is taken off only when more than 5 hours were worked


class Refused(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def minutes(value):
    try:
        hours, mins = str(value).strip().split(':')[:2]
        total = int(hours) * 60 + int(mins)
        return total if 0 <= total < 24 * 60 else None
    except (ValueError, AttributeError):
        return None


def parse_month(value):
    try:
        first = datetime.strptime(str(value or ''), '%Y-%m').date()
    except ValueError:
        today = timezone.localdate()
        first = today.replace(day=1)
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    return first.strftime('%Y-%m'), first, last


def shift_of(settings, profile=None):
    start = minutes((profile and profile.shift_start) or settings.shift_start)
    end = minutes((profile and profile.shift_end) or settings.shift_end)
    length = end - start
    standard = length - settings.break_minutes if length > LONG_DAY else length
    return start, end, max(standard, 1)


def day_time(check_in, check_out, shift, settings):
    """(normal minutes, overtime minutes) of one day, or None when a punch is missing."""
    start, end, standard = shift
    came, left = minutes(check_in), minutes(check_out)
    if came is None or left is None:
        return None
    if left < came:          # worked past midnight
        left += 24 * 60
    counted_from = start if came <= start + settings.grace_minutes else came
    normal = max(0, min(left, end) - counted_from)
    if normal > LONG_DAY:
        normal -= settings.break_minutes
    overtime = max(0, left - max(end, came))
    block = max(1, settings.ot_block_minutes)
    return min(normal, standard), overtime // block * block


def money(value):
    return round(value + 1e-9, 2)


def figures_for(records, profile, settings, advances, carried, today):
    """One employee's month."""
    shift = shift_of(settings, profile)
    standard = shift[2]
    rate = profile.daily_rate if profile else 0
    normal = overtime = present = 0
    days, missing = [], []
    for record in records:
        came, left = record.check_in or record.first_in, record.check_out or record.last_out
        if not came and not left:
            continue
        worked = day_time(came, left, shift, settings)
        present += 1
        if worked is None:
            if record.date < today:
                missing.append(record.date.isoformat())
            worked = (0, 0)
        normal += worked[0]
        overtime += worked[1]
        days.append({
            'date': record.date.isoformat(), 'check_in': came, 'check_out': left,
            'normal_hours': round(worked[0] / 60, 2), 'ot_hours': round(worked[1] / 60, 2),
            'amount': money(rate * (worked[0] + worked[1] * settings.ot_multiplier) / standard),
            'missing': record.date.isoformat() in missing, 'corrected': record.is_manually_approved,
        })
    normal_pay = money(rate * normal / standard)
    ot_pay = money(rate * overtime * settings.ot_multiplier / standard)
    total = {kind: money(sum(a.amount for a in advances if a.kind == kind)) for kind in ('kharchi', 'deduction', 'addition')}
    gross = money(normal_pay + ot_pay)
    net = round(gross - total['kharchi'] - total['deduction'] + total['addition'] + carried)
    return {
        'daily_rate': rate, 'hour_rate': money(rate * 60 / standard), 'shift_hours': round(standard / 60, 2),
        'present_days': present, 'normal_hours': round(normal / 60, 2), 'ot_hours': round(overtime / 60, 2),
        'total_hours': round((normal + overtime) / 60, 2), 'normal_pay': normal_pay, 'ot_pay': ot_pay, 'gross': gross,
        'kharchi': total['kharchi'], 'deduction': total['deduction'], 'addition': total['addition'],
        'carried': carried, 'net': net, 'missing_days': missing,
    }, days


def staff_for(attended_ids):
    from .views import attendance_staff
    return attendance_staff(attended_ids)


def build(month_value, only=None):
    """The whole sheet (or one employee when `only` is given)."""
    month, first, last = parse_month(month_value)
    settings, today = WageSettings.load(), timezone.localdate()
    records = AttendanceRecord.objects.filter(date__gte=first, date__lte=last).order_by('date')
    if only:
        records = records.filter(employee_id=only)
    by_employee = defaultdict(list)
    for record in records:
        by_employee[record.employee_id].append(record)
    users = User.objects.filter(id=only) if only else staff_for(by_employee)
    profiles = {p.employee_id: p for p in WageProfile.objects.all()}
    advances = defaultdict(list)
    for advance in WageAdvance.objects.filter(month=month):
        advances[advance.employee_id].append(advance)
    previous = (first.replace(day=1) - date.resolution).strftime('%Y-%m')
    carried = dict(WagePayment.objects.filter(month=previous, balance__lt=0).values_list('employee_id', 'balance'))
    paid = {p.employee_id: p for p in WagePayment.objects.filter(month=month)}
    from .models import SalaryStructure
    structs = {}
    for st in SalaryStructure.objects.filter(status='Active').order_by('effective_from', 'id'):
        structs[st.employee_id] = st

    rows = []
    for user in users:
        profile = profiles.get(user.id)
        figures, days = figures_for(by_employee.get(user.id, []), profile, settings, advances[user.id],
                                    carried.get(user.id, 0), today)
        st = structs.get(user.id)
        suggested = 0
        if st:
            sg = sum(float(getattr(st, f, 0) or 0) for f in (
                'basic_salary', 'hra', 'conveyance_allowance', 'medical_allowance',
                'special_allowance', 'washing_allowance', 'bonus',
            ))
            if sg > 0:
                suggested = round(sg / 30, 2)
        payment = paid.get(user.id)
        if payment:
            figures = {**figures, **payment.figures}
        row = {
            'employee_id': user.id, 'name': user.name or user.username, 'department': user.department_name or '',
            'own_start': profile.shift_start if profile else '', 'own_end': profile.shift_end if profile else '',
            'suggested_rate': suggested,
            **figures,
            'paid': None if not payment else {'amount': payment.amount_paid, 'date': payment.paid_date, 'mode': payment.mode,
                                              'by': payment.paid_by, 'balance': payment.balance},
        }
        if only:
            row['days'] = days
            row['advances'] = [{'id': a.id, 'kind': a.kind, 'amount': a.amount, 'date': a.date, 'note': a.note,
                                'given_by': a.given_by} for a in advances[user.id]]
        rows.append(row)
    rows.sort(key=lambda r: (r['department'], r['name'].lower()))
    return {
        'month': month, 'rows': rows, 'month_over': last < today,
        'settings': {k: getattr(settings, k) for k in ('shift_start', 'shift_end', 'break_minutes', 'grace_minutes',
                                                       'ot_multiplier', 'ot_block_minutes', 'kharchi_day', 'kharchi_limit')},
        'shift_hours': round(shift_of(settings)[2] / 60, 2),
    }


# ------------------------------------------------------------------------------------------------ changes

def name_of(user):
    return user.get_full_name() or user.get_username()


def number(value, label, minimum=0):
    try:
        value = float(value if value not in (None, '') else 0)
    except (TypeError, ValueError):
        raise Refused(f'{label} must be a number.')
    if not minimum <= value < 10_000_000:
        raise Refused(f'{label} is not a valid amount.')
    return value


def clock(value, label, blank=False):
    value = str(value or '').strip()
    if not value and blank:
        return ''
    if minutes(value) is None:
        raise Refused(f'{label} must be a time like 08:30.')
    return f'{minutes(value) // 60:02d}:{minutes(value) % 60:02d}'


def save_rates(rows, user):
    for row in rows or []:
        employee = str(row.get('employee_id') or '')
        if not User.objects.filter(id=employee).exists():
            raise Refused(f'Unknown employee {employee}.')
        start, end = clock(row.get('shift_start'), 'Own start time', True), clock(row.get('shift_end'), 'Own end time', True)
        settings = WageSettings.load()
        if minutes(end or settings.shift_end) <= minutes(start or settings.shift_start):
            raise Refused('Shift end must be after shift start.')
        WageProfile.objects.update_or_create(employee_id=employee, defaults={
            'daily_rate': number(row.get('daily_rate'), 'Daily rate'), 'shift_start': start, 'shift_end': end,
            'updated_by': name_of(user)})


def add_advances(data, user):
    month, _, _ = parse_month(data.get('month'))
    kind = data.get('kind') if data.get('kind') in ('kharchi', 'deduction', 'addition') else 'kharchi'
    try:
        when = datetime.strptime(str(data.get('date')), '%Y-%m-%d').date()
    except ValueError:
        raise Refused('Choose the date.')
    limit = WageSettings.load().kharchi_limit
    added = 0
    for row in data.get('rows') or []:
        amount = number(row.get('amount'), 'Amount')
        if not amount:
            continue
        employee = User.objects.filter(id=str(row.get('employee_id') or '')).first()
        if not employee:
            raise Refused('Unknown employee.')
        label = employee.name or employee.username
        if WagePayment.objects.filter(employee_id=employee.id, month=month).exists():
            raise Refused(f'{label}: salary of {month} is already paid.')
        if kind == 'kharchi':
            taken = sum(a.amount for a in WageAdvance.objects.filter(employee_id=employee.id, month=month, kind='kharchi'))
            if taken + amount > limit:
                raise Refused(f'{label}: kharchi limit is ₹{limit}. Already given ₹{taken:g} this month.')
        WageAdvance.objects.create(employee_id=employee.id, month=month, kind=kind, amount=amount, date=when,
                                   note=str(data.get('note') or '')[:200], given_by=name_of(user))
        added += 1
    if not added:
        raise Refused('Enter an amount for at least one employee.')
    return added


def pay(data, user):
    month, _, last = parse_month(data.get('month'))
    if last >= timezone.localdate() and not data.get('early'):
        raise Refused('This month is not over yet.')
    wanted = list(data.get('employee_ids') or [])
    if not wanted:
        raise Refused('Select the employees to pay.')
    sheet = {r['employee_id']: r for r in build(month)['rows']}
    done = 0
    for employee in wanted:
        row = sheet.get(employee)
        if not row or row['paid']:
            continue
        if not row['daily_rate']:
            raise Refused(f"{row['name']}: set the daily rate first.")
        if row['missing_days'] and not data.get('ignore_missing'):
            raise Refused(f"{row['name']}: {len(row['missing_days'])} day(s) have a missing punch. Correct them first.")
        figures = {k: row[k] for k in (
            'daily_rate', 'hour_rate', 'shift_hours', 'present_days', 'normal_hours', 'ot_hours', 'total_hours', 'normal_pay',
            'ot_pay', 'gross', 'kharchi', 'deduction', 'addition', 'carried', 'net', 'missing_days')}
        WagePayment.objects.create(
            employee_id=employee, month=month, figures=figures, amount_paid=max(0, row['net']), balance=min(0, row['net']),
            mode=str(data.get('mode') or 'Cash')[:20], paid_by=name_of(user))
        done += 1
    return done


def correct_day(data, user):
    """Fix a missing / wrong punch. Written to attendance, so the attendance page and the next machine sync keep it."""
    employee = User.objects.filter(id=str(data.get('employee_id') or '')).first()
    if not employee:
        raise Refused('Unknown employee.')
    try:
        when = datetime.strptime(str(data.get('date')), '%Y-%m-%d').date()
    except ValueError:
        raise Refused('Choose the date.')
    if when > timezone.localdate():
        raise Refused('The date cannot be in the future.')
    if WagePayment.objects.filter(employee_id=employee.id, month=when.strftime('%Y-%m')).exists():
        raise Refused('Salary of that month is already paid.')
    came, left = clock(data.get('check_in'), 'IN time'), clock(data.get('check_out'), 'OUT time')
    record = AttendanceRecord.objects.filter(employee_id=employee.id, date=when).first() or \
        AttendanceRecord(employee_id=employee.id, date=when, employee_name=(employee.name or employee.username)[:128],
                         department=employee.department_name or '', status='Present')
    record.check_in = record.first_in = came
    record.check_out = record.last_out = left
    worked = minutes(left) - minutes(came)
    record.total_hours = round((worked if worked >= 0 else worked + 1440) / 60, 2)
    record.is_missing_punch, record.is_manually_approved, record.source = False, True, 'Manual Override'
    record.remarks = f'Punch corrected in wage sheet by {name_of(user)}'
    record.save()


# ------------------------------------------------------------------------------------------------ views

class _AdminOnly(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not is_admin(request.user):
            raise Refused('Only the admin can see salaries.', 403)

    def handle_exception(self, exc):
        if isinstance(exc, Refused):
            return Response({'error': str(exc)}, status=exc.code)
        return super().handle_exception(exc)


class Sheet(_AdminOnly):
    def get(self, request):
        return Response(build(request.query_params.get('month')))


class Export(_AdminOnly):
    def get(self, request):
        import csv
        import io
        from django.http import HttpResponse
        data = build(request.query_params.get('month'))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['Employee ID', 'Name', 'Department', 'Daily Rate', 'Suggested Rate', 'Present Days', 'Normal Hours', 'OT Hours',
                    'Total Hours', 'Normal Pay', 'OT Pay', 'Gross', 'Kharchi', 'Deduction', 'Addition', 'Carried', 'To Pay', 'Paid Status'])
        for r in data['rows']:
            w.writerow([r['employee_id'], r['name'], r['department'], r['daily_rate'], r.get('suggested_rate', 0), r['present_days'],
                        r['normal_hours'], r['ot_hours'], r['total_hours'], r['normal_pay'], r['ot_pay'], r['gross'],
                        r['kharchi'], r['deduction'], r['addition'], r['carried'], r['net'], 'Paid' if r['paid'] else 'Unpaid'])
        resp = HttpResponse('\ufeff' + buf.getvalue(), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="wage_sheet_{data["month"]}.csv"'
        return resp


class EmployeeMonth(_AdminOnly):
    def get(self, request, employee_id):
        sheet = build(request.query_params.get('month'), only=employee_id)
        if not sheet['rows']:
            raise Refused('Employee not found.', 404)
        return Response(sheet)


class Rates(_AdminOnly):
    def post(self, request):
        with transaction.atomic():
            save_rates(request.data.get('rows'), request.user)
        return Response({'ok': True})


class Advances(_AdminOnly):
    def post(self, request):
        with transaction.atomic():
            added = add_advances(request.data, request.user)
        return Response({'added': added}, status=201)


class AdvanceDetail(_AdminOnly):
    def delete(self, request, pk):
        advance = WageAdvance.objects.filter(pk=pk).first()
        if not advance:
            raise Refused('Entry not found.', 404)
        if WagePayment.objects.filter(employee_id=advance.employee_id, month=advance.month).exists():
            raise Refused('Salary of that month is already paid.')
        advance.delete()
        return Response({'ok': True})


class Pay(_AdminOnly):
    def post(self, request):
        with transaction.atomic():
            done = pay(request.data, request.user)
        return Response({'paid': done})


class Unpay(_AdminOnly):
    def post(self, request):
        month, _, _ = parse_month(request.data.get('month'))
        payment = WagePayment.objects.filter(month=month, employee_id=request.data.get('employee_id')).first()
        if not payment:
            raise Refused('That salary is not marked paid.', 404)
        if payment.balance < 0 and WagePayment.objects.filter(employee_id=payment.employee_id, month__gt=month).exists():
            raise Refused('A later month already recovered the balance. Undo that month first.')
        payment.delete()
        return Response({'ok': True})


class CorrectDay(_AdminOnly):
    def post(self, request):
        correct_day(request.data, request.user)
        return Response({'ok': True})


class Settings(_AdminOnly):
    def post(self, request):
        settings, data = WageSettings.load(), request.data
        settings.shift_start = clock(data.get('shift_start'), 'Start time')
        settings.shift_end = clock(data.get('shift_end'), 'End time')
        if minutes(settings.shift_end) <= minutes(settings.shift_start):
            raise Refused('Shift end must be after shift start.')
        for key, label, top in (('break_minutes', 'Break', 240), ('grace_minutes', 'Grace', 120), ('ot_block_minutes', 'Overtime block', 60),
                                ('kharchi_day', 'Kharchi date', 28), ('kharchi_limit', 'Kharchi limit', 1_000_000)):
            value = int(number(data.get(key), label))
            if value > top:
                raise Refused(f'{label} cannot be more than {top}.')
            setattr(settings, key, value)
        settings.ot_multiplier = number(data.get('ot_multiplier'), 'Overtime rate', 0)
        settings.save()
        return Response({'ok': True})
