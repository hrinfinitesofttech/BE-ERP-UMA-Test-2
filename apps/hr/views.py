from apps.core.approval_routes import find_user, refusal, routed_ids
from apps.core.softdelete import SoftDeleteViewSetMixin
from .weekly_off import weekly_off_name, weekly_off_weekday
from rest_framework import viewsets, status, permissions
from rest_framework.views import APIView
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import Q
from django.utils import timezone
from apps.authentication.models import User
from apps.core.rbac_permissions import (
    company_admin_q, is_company_admin,
    is_super_admin,
    is_admin,
    is_department_manager,
    compute_effective_permissions,
)
from .models import (
    Designation, EmployeeDocument, ShiftMaster, AttendanceRecord,
    LeaveType, LeaveBalance, LeaveRequest, WFHRequest, MissedPunchRequest, AttendanceRegularization,
    OvertimeRecord, EarlyCheckoutRequest, SalaryComponent, SalaryStructure,
    PayrollRecord, EmployeeAdvanceLoan, ReimbursementExpense,
    EmployeeOnboarding, EmployeeTransfer, EmployeePromotion, EmployeeExit,
    Holiday, EmployeeAppraisal
)
from .serializers import (
    DesignationSerializer, EmployeeDocumentSerializer, ShiftMasterSerializer,
    AttendanceRecordSerializer, LeaveTypeSerializer, LeaveBalanceSerializer,
    LeaveRequestSerializer, WFHRequestSerializer,
    MissedPunchRequestSerializer, AttendanceRegularizationSerializer,
    OvertimeRecordSerializer, EarlyCheckoutRequestSerializer,
    SalaryComponentSerializer, SalaryStructureSerializer, PayrollRecordSerializer,
    EmployeeAdvanceLoanSerializer, ReimbursementExpenseSerializer,
    EmployeeOnboardingSerializer, EmployeeTransferSerializer,
    EmployeePromotionSerializer, EmployeeExitSerializer,
    HolidaySerializer, EmployeeAppraisalSerializer
)


class DesignationViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = Designation.objects.all().order_by('-id')
    serializer_class = DesignationSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['designation_code', 'designation_name', 'department']
    filterset_fields = ['status', 'department']


class EmployeeDocumentViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeeDocument.objects.all().order_by('-id')
    serializer_class = EmployeeDocumentSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['employee_name', 'document_type', 'document_number']
    filterset_fields = ['verification_status', 'employee_id']


class ShiftMasterViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ShiftMaster.objects.all().order_by('-id')
    serializer_class = ShiftMasterSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['shift_name']
    filterset_fields = ['status']


class LeaveTypeViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = LeaveType.objects.all().order_by('-id')
    serializer_class = LeaveTypeSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['leave_code', 'leave_name']
    filterset_fields = ['status']


def _current_fy(today=None):
    from datetime import date as _d
    t = today or _d.today()
    y = t.year if t.month >= 4 else t.year - 1
    return f'{y}-{str(y + 1)[2:]}'


def _ensure_leave_balance(emp_id, emp_name='', dept='', lt=None, fy=None):
    """Find (or auto-create) a LeaveBalance row for employee + leave type (matching both '2026-27' & '2026-2027')."""
    if not emp_id or not lt:
        return None
    fy = fy or _current_fy()
    alt_fy = f'{fy[:4]}-20{fy[-2:]}' if len(fy) == 7 and '-' in fy else fy
    bal = LeaveBalance.objects.filter(
        employee_id=emp_id, leave_type_id=lt.id, financial_year__in=[fy, alt_fy]
    ).order_by('-updated_at').first()
    if not bal:
        bal = LeaveBalance.objects.filter(employee_id=emp_id, leave_type_id=lt.id).order_by('-updated_at').first()
    if not bal:
        bal = LeaveBalance.objects.filter(employee_id=emp_id, leave_code__iexact=lt.leave_code).order_by('-updated_at').first()
    if not bal:
        from decimal import Decimal
        quota = Decimal(str(lt.annual_quota or 0)).quantize(Decimal('0.1'))
        if not emp_name:
            u = User.objects.filter(id=emp_id).first()
            emp_name = (u.name or f'{u.first_name} {u.last_name}'.strip() or u.username) if u else emp_id
            dept = dept or (u.department_name if u else '')
        bid = f'LB-{emp_id}-{lt.leave_code or lt.id}'[:64]
        bal, _ = LeaveBalance.objects.get_or_create(
            employee_id=emp_id, leave_type_id=lt.id, financial_year=fy,
            defaults={
                'id': bid if not LeaveBalance.objects.filter(id=bid).exists() else f'{bid}-{fy}'[:64],
                'employee_name': (emp_name or emp_id)[:128],
                'department': (dept or '')[:128],
                'leave_code': (lt.leave_code or '')[:32],
                'leave_name': (lt.leave_name or '')[:128],
                'total_credited': quota,
                'used': Decimal('0.0'),
                'pending_approval': Decimal('0.0'),
                'available_balance': quota,
            }
        )
    return bal


def _seed_leave_balances_for_employee(user_obj, fy=None):
    if not user_obj:
        return
    name = getattr(user_obj, 'name', '') or f'{user_obj.first_name} {user_obj.last_name}'.strip() or user_obj.username
    dept = getattr(user_obj, 'department_name', '') or ''
    for lt in LeaveType.objects.filter(status__iexact='Active'):
        _ensure_leave_balance(user_obj.id, name, dept, lt, fy=fy)


def _resolve_leave_type(leave_type_id='', leave_name=''):
    lt = None
    if leave_type_id:
        lt = LeaveType.objects.filter(Q(id=leave_type_id) | Q(leave_code__iexact=leave_type_id)).first()
    if not lt and leave_name:
        lt = LeaveType.objects.filter(Q(leave_name__iexact=leave_name) | Q(leave_code__iexact=leave_name)).first()
    return lt


def _holiday_applies_to(holiday, dept_name=''):
    if not holiday or holiday.is_optional:
        return False
    depts = holiday.applicable_departments or []
    if not depts:
        return True
    norm = [str(d or '').strip().lower() for d in depts if str(d or '').strip()]
    if not norm or any(d in ('all', 'all departments', 'every department') for d in norm):
        return True
    return (dept_name or '').strip().lower() in norm


class LeaveBalanceViewSet(viewsets.ModelViewSet):
    queryset = LeaveBalance.objects.all().order_by('-id')
    serializer_class = LeaveBalanceSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['employee_name', 'leave_code', 'leave_name']
    filterset_fields = ['employee_id', 'financial_year']

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return LeaveBalance.objects.none()
        if is_super_admin(user) or is_admin(user):
            qs = LeaveBalance.objects.all().order_by('-id')
        elif is_department_manager(user):
            dept_name = getattr(user, 'department_name', '')
            qs = (LeaveBalance.objects.filter(department__iexact=dept_name) if dept_name else LeaveBalance.objects.filter(employee_id=user.id)).order_by('-id')
        else:
            qs = LeaveBalance.objects.filter(employee_id=user.id).order_by('-id')
        p = self.request.query_params
        emp_id = p.get('employee_id') or p.get('employeeId')
        if emp_id:
            # Auto-seed missing leave balance rows so every employee sees accurate quotas
            if not qs.filter(employee_id=emp_id).exists() and (is_admin(user) or is_super_admin(user) or str(user.id) == str(emp_id)):
                u = User.objects.filter(id=emp_id).first()
                if u:
                    _seed_leave_balances_for_employee(u)
            qs = qs.filter(employee_id=emp_id)
        if p.get('financial_year'):
            qs = qs.filter(financial_year=p['financial_year'])
        if p.get('leave_type_id') or p.get('leaveTypeId'):
            qs = qs.filter(leave_type_id=p.get('leave_type_id') or p.get('leaveTypeId'))
        return qs


def attendance_staff(attended_ids):
    """
    Who an attendance sheet is about: the employees on the punch machine, plus anyone else who has attendance in the
    period. Accounts that are not on the machine are not "Absent". Until the machine list is known: all active users.
    """
    users = User.objects.filter(is_active=True).exclude(company_admin_q()).order_by('id')
    config = punch_sync.active_config()
    if not config or not config.machine_codes:
        return users
    on_machine = BiometricEmployeeMapping.objects.filter(
        is_active=True, machine_emp_code__in=config.machine_codes).values_list('employee_id', flat=True)
    return users.filter(Q(id__in=on_machine) | Q(id__in=list(attended_ids)))


class AttendanceRecordViewSet(viewsets.ModelViewSet):
    queryset = AttendanceRecord.objects.all().order_by('-date', '-id')
    serializer_class = AttendanceRecordSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['employee_name', 'department']
    filterset_fields = ['status', 'employee_id', 'date']

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return AttendanceRecord.objects.none()
        if is_super_admin(user) or is_admin(user):
            qs = AttendanceRecord.objects.all()
        elif is_department_manager(user):
            dept_name = getattr(user, 'department_name', '')
            qs = AttendanceRecord.objects.filter(department__iexact=dept_name) if dept_name else AttendanceRecord.objects.filter(employee_id=user.id)
        else:
            qs = AttendanceRecord.objects.filter(employee_id=user.id)

        # Optional filters
        date_param = self.request.query_params.get('date')
        if date_param:
            qs = qs.filter(date=date_param)
        # Optional range so clients can load a recent window instead of the full history
        date_from = self.request.query_params.get('date_from') or self.request.query_params.get('dateFrom')
        date_to = self.request.query_params.get('date_to') or self.request.query_params.get('dateTo')
        try:
            if date_from:
                qs = qs.filter(date__gte=date_from)
            if date_to:
                qs = qs.filter(date__lte=date_to)
        except (ValueError, TypeError, Exception):
            pass
        emp_param = self.request.query_params.get('employee_id') or self.request.query_params.get('employeeId')
        if emp_param:
            if is_super_admin(user) or is_admin(user):
                qs = qs.filter(employee_id=emp_param)
            elif is_department_manager(user):
                qs = qs.filter(employee_id=emp_param)
            elif emp_param == user.id:
                qs = qs.filter(employee_id=user.id)
            else:
                return AttendanceRecord.objects.none()
        return qs.order_by('-date', '-id')

    @action(detail=False, methods=['post'], url_path='check-in')
    def check_in(self, request):
        from datetime import datetime, date
        user = request.user
        if not user.is_authenticated:
            return Response({'error': 'Authentication required'}, status=status.HTTP_401_UNAUTHORIZED)

        emp_id = user.id
        emp_name = user.name or f"{user.first_name} {user.last_name}".strip() or user.username
        dept = user.department_name or (user.department.name if user.department else 'General')

        # Allow authorized managers/admins to punch for employee in scope
        target_emp_id = request.data.get('employee_id') or request.data.get('employeeId')
        if target_emp_id and target_emp_id != emp_id:
            if is_super_admin(user) or is_admin(user) or is_department_manager(user):
                target_user = User.objects.filter(id=target_emp_id).first()
                if target_user:
                    if is_department_manager(user) and not is_admin(user):
                        if target_user.department_name != dept:
                            return Response({'error': 'Cannot record attendance for employee outside your department.'}, status=status.HTTP_403_FORBIDDEN)
                    emp_id = target_user.id
                    emp_name = target_user.name or f"{target_user.first_name} {target_user.last_name}".strip() or target_user.username
                    dept = target_user.department_name or dept
            else:
                return Response({'error': 'Cannot punch in for another employee.'}, status=status.HTTP_403_FORBIDDEN)

        if is_company_admin(User.objects.filter(id=emp_id).first()):
            return Response({'success': False, 'error': 'Admin accounts do not punch in / out.'}, status=status.HTTP_400_BAD_REQUEST)

        today = date.today()
        now_dt = datetime.now()
        now_time = now_dt.strftime('%H:%M')

        # Duplicate check-in prevention
        existing = AttendanceRecord.objects.filter(employee_id=emp_id, date=today).first()
        if existing and existing.check_in:
            return Response({
                'success': False,
                'error': f"Duplicate punch: Already checked in for today at {existing.check_in}.",
                'record': AttendanceRecordSerializer(existing).data
            }, status=status.HTTP_400_BAD_REQUEST)

        # Shift & Late calculation
        shift = ShiftMaster.objects.filter(status='Active').first()
        shift_name = shift.shift_name if shift else 'General Day Shift (09:00 - 18:00)'
        grace_period = shift.grace_period_minutes if shift else 15
        start_time_str = shift.start_time if shift else '09:00'

        late_minutes = 0
        att_status = 'Present'
        try:
            shift_start_dt = datetime.strptime(f"{today} {start_time_str}", '%Y-%m-%d %H:%M')
            punch_dt = datetime.strptime(f"{today} {now_time}", '%Y-%m-%d %H:%M')
            diff_secs = (punch_dt - shift_start_dt).total_seconds()
            diff_mins = int(diff_secs / 60)
            if diff_mins > grace_period:
                late_minutes = diff_mins
                att_status = 'Late'
        except Exception:
            pass

        import uuid
        if not existing:
            record = AttendanceRecord.objects.create(
                id=f"ATT-{uuid.uuid4().hex[:10].upper()}",
                employee_id=emp_id,
                employee_name=emp_name,
                department=dept,
                date=today,
                shift_name=shift_name,
                check_in=now_time,
                late_minutes=late_minutes,
                status=att_status,
                source='Web Punch Portal',
                remarks=f"Punched in at {now_time}" + (f" ({late_minutes}m late)" if late_minutes > 0 else "")
            )
        else:
            record = existing
            record.check_in = now_time
            record.shift_name = shift_name
            record.late_minutes = late_minutes
            record.status = att_status
            record.remarks = f"Punched in at {now_time}" + (f" ({late_minutes}m late)" if late_minutes > 0 else "")
            record.save()

        return Response({
            'success': True,
            'message': f"Checked in successfully at {record.check_in}" + (f" ({late_minutes} min late)" if late_minutes > 0 else ""),
            'record': AttendanceRecordSerializer(record).data
        })

    @action(detail=False, methods=['post'], url_path='check-out')
    def check_out(self, request):
        from datetime import datetime, date
        user = request.user
        if not user.is_authenticated:
            return Response({'error': 'Authentication required'}, status=status.HTTP_401_UNAUTHORIZED)

        emp_id = user.id
        target_emp_id = request.data.get('employee_id') or request.data.get('employeeId')
        if target_emp_id and target_emp_id != emp_id:
            if is_super_admin(user) or is_admin(user) or is_department_manager(user):
                emp_id = target_emp_id
            else:
                return Response({'error': 'Cannot punch out for another employee.'}, status=status.HTTP_403_FORBIDDEN)

        if is_company_admin(User.objects.filter(id=emp_id).first()):
            return Response({'success': False, 'error': 'Admin accounts do not punch in / out.'}, status=status.HTTP_400_BAD_REQUEST)

        today = date.today()
        record = AttendanceRecord.objects.filter(employee_id=emp_id, date=today).first()
        if not record or not record.check_in:
            return Response({
                'success': False,
                'error': 'Cannot check out without checking in first.'
            }, status=status.HTTP_400_BAD_REQUEST)

        if record.check_out:
            return Response({
                'success': False,
                'error': f"Duplicate punch: Already checked out for today at {record.check_out}.",
                'record': AttendanceRecordSerializer(record).data
            }, status=status.HTTP_400_BAD_REQUEST)

        now_time = datetime.now().strftime('%H:%M')
        record.check_out = now_time

        # Calculate working hours
        try:
            t_in = datetime.strptime(record.check_in, '%H:%M')
            t_out = datetime.strptime(now_time, '%H:%M')
            diff_hours = (t_out - t_in).total_seconds() / 3600.0
            if diff_hours > 0:
                record.total_hours = round(diff_hours, 2)
        except Exception:
            pass

        # Early checkout calculation
        shift = ShiftMaster.objects.filter(status='Active').first()
        if shift and shift.end_time:
            try:
                shift_end_dt = datetime.strptime(shift.end_time, '%H:%M')
                punch_out_dt = datetime.strptime(now_time, '%H:%M')
                early_diff = (shift_end_dt - punch_out_dt).total_seconds() / 60.0
                if early_diff > 0:
                    record.early_checkout_minutes = int(early_diff)
            except Exception:
                pass

        record.save()
        return Response({
            'success': True,
            'message': f"Checked out successfully at {record.check_out}. Total hours worked: {record.total_hours} hrs.",
            'record': AttendanceRecordSerializer(record).data
        })

    @action(detail=False, methods=['get'], url_path='monthly-summary')
    def monthly_summary(self, request):
        from datetime import date
        import calendar
        user = request.user
        emp_id = request.query_params.get('employee_id') or request.query_params.get('employeeId') or user.id

        if emp_id != user.id and not (is_super_admin(user) or is_admin(user) or is_department_manager(user)):
            return Response({'error': 'Unauthorized to view monthly summary of another employee.'}, status=status.HTTP_403_FORBIDDEN)

        today = date.today()
        month = int(request.query_params.get('month', today.month))
        year = int(request.query_params.get('year', today.year))

        num_days = calendar.monthrange(year, month)[1]
        start_date = date(year, month, 1)
        end_date = date(year, month, num_days)

        records = AttendanceRecord.objects.filter(
            employee_id=emp_id,
            date__gte=start_date,
            date__lte=end_date
        )
        record_map = {r.date.isoformat(): r for r in records}

        holidays = Holiday.objects.filter(
            holiday_date__gte=start_date,
            holiday_date__lte=end_date,
            is_optional=False,
        )
        holiday_map = {h.holiday_date.isoformat(): h.holiday_name for h in holidays}

        days_list = []
        present_count = 0
        late_count = 0
        absent_count = 0
        leave_count = 0
        weekly_off_count = 0
        holiday_count = 0
        total_hours = 0.0

        for day_num in range(1, num_days + 1):
            curr_date = date(year, month, day_num)
            date_str = curr_date.isoformat()
            is_sunday = curr_date.weekday() == weekly_off_weekday()
            rec = record_map.get(date_str)
            h_name = holiday_map.get(date_str)

            if rec:
                day_status = rec.status
                check_in = rec.check_in
                check_out = rec.check_out
                hours = float(rec.total_hours or 0)
                total_hours += hours
                if rec.status == 'Late' or rec.late_minutes > 0:
                    late_count += 1
                    present_count += 1
                elif 'Leave' in rec.status:
                    leave_count += 1
                elif rec.status == 'Absent':
                    absent_count += 1
                else:
                    present_count += 1
            elif h_name:
                day_status = 'Holiday'
                check_in = ''
                check_out = ''
                hours = 0.0
                holiday_count += 1
            elif is_sunday:
                day_status = 'Weekly Off'
                check_in = ''
                check_out = ''
                hours = 0.0
                weekly_off_count += 1
            else:
                if curr_date < today:
                    day_status = 'Absent'
                    absent_count += 1
                else:
                    day_status = 'Upcoming'
                check_in = ''
                check_out = ''
                hours = 0.0

            days_list.append({
                'date': date_str,
                'day': curr_date.strftime('%a'),
                'status': day_status,
                'checkIn': check_in,
                'checkOut': check_out,
                'totalHours': hours,
                'holidayName': h_name or ''
            })

        total_working_days = num_days - weekly_off_count - holiday_count

        return Response({
            'month': month,
            'year': year,
            'employeeId': emp_id,
            'totalDays': num_days,
            'workingDays': total_working_days,
            'presentDays': present_count,
            'lateDays': late_count,
            'absentDays': absent_count,
            'leaveDays': leave_count,
            'weeklyOffs': weekly_off_count,
            'holidays': holiday_count,
            'totalHours': round(total_hours, 2),
            'calendar': days_list
        })

    @action(detail=False, methods=['get'], url_path='my-history')
    def my_history(self, request):
        user = request.user
        emp_id = user.id if user.is_authenticated else 'EMP-001'
        records = AttendanceRecord.objects.filter(employee_id=emp_id).order_by('-date')
        return Response(AttendanceRecordSerializer(records, many=True).data)

    @action(detail=False, methods=['get'], url_path='daily-sheet')
    def daily_sheet(self, request):
        """
        Returns attendance status for ALL active ERP employees for a specified date.
        If an employee has no punch on that date, status is properly determined
        as Holiday / Weekly Off / On Leave / Absent instead of omitting them.
        """
        from datetime import datetime, date
        user = request.user
        date_str = request.query_params.get('date')
        if date_str:
            try:
                selected_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                selected_date = date.today()
        else:
            selected_date = date.today()

        today = date.today()
        is_sunday = selected_date.weekday() == weekly_off_weekday()
        day_holidays = list(Holiday.objects.filter(holiday_date=selected_date, is_optional=False))
        company_holiday = next((h for h in day_holidays if _holiday_applies_to(h, '') or not (h.applicable_departments or [])), None)
        if not company_holiday and day_holidays:
            company_holiday = next((h for h in day_holidays if any(str(d).strip().lower() in ('all', 'all departments') for d in (h.applicable_departments or []))), None)

        mappings = {
            m.employee_id: m.machine_emp_code
            for m in BiometricEmployeeMapping.objects.filter(is_active=True)
        }

        records_map = {
            r.employee_id: r
            for r in AttendanceRecord.objects.filter(date=selected_date)
        }
        all_employees = attendance_staff(records_map)

        leaves_map = {
            lr.employee_id: lr
            for lr in LeaveRequest.objects.filter(
                status='Approved',
                from_date__lte=selected_date,
                to_date__gte=selected_date
            )
        }

        items = []
        present_count = 0
        absent_count = 0
        late_count = 0
        half_day_count = 0
        leave_count = 0
        holiday_count = 0
        weekly_off_count = 0
        expected_count = 0
        missing_punch_count = 0

        for emp in all_employees:
            rec = records_map.get(emp.id)
            leave = leaves_map.get(emp.id)
            machine_code = mappings.get(emp.id, '')
            emp_holiday = next((h for h in day_holidays if _holiday_applies_to(h, emp.department_name or '')), None)
            worked_on_holiday = False

            if emp_holiday:
                status_val = 'Holiday'
                first_in = (rec.first_in or rec.check_in) if rec else ''
                last_out = (rec.last_out or rec.check_out) if rec else ''
                punch_count = (rec.punch_count or (1 if first_in and not last_out else (2 if first_in and last_out else 0))) if rec else 0
                total_hours = float(rec.total_hours or 0.0) if rec else 0.0
                late_mins = 0
                is_missing = False
                worked_on_holiday = bool(rec and (first_in or last_out))
                source = (rec.source if rec else 'System') or 'System'
                remarks = f'{emp_holiday.holiday_name} (Worked on Holiday)' if worked_on_holiday else emp_holiday.holiday_name
                is_manual = bool(rec.is_manually_approved) if rec else False
            elif rec:
                status_val = rec.status
                first_in = rec.first_in or rec.check_in
                last_out = rec.last_out or rec.check_out
                punch_count = rec.punch_count or (1 if first_in and not last_out else (2 if first_in and last_out else 0))
                total_hours = float(rec.total_hours or 0.0)
                late_mins = rec.late_minutes or 0
                is_missing = rec.is_missing_punch or (selected_date < today and bool(first_in) and not bool(last_out))
                source = rec.source or 'Biometric System'
                remarks = rec.remarks or ''
                is_manual = rec.is_manually_approved
            elif leave:
                status_val = 'Half Day Leave' if leave.is_half_day else 'On Leave'
                first_in = ''
                last_out = ''
                punch_count = 0
                total_hours = 0.0
                late_mins = 0
                is_missing = False
                source = 'Leave System'
                remarks = f"Approved Leave: {leave.leave_name}"
                is_manual = False
            elif is_sunday:
                status_val = 'Weekly Off'
                first_in = ''
                last_out = ''
                punch_count = 0
                total_hours = 0.0
                late_mins = 0
                is_missing = False
                source = 'System'
                remarks = weekly_off_name()
                is_manual = False
            else:
                status_val = 'Absent' if selected_date <= today else 'Upcoming'
                first_in = ''
                last_out = ''
                punch_count = 0
                total_hours = 0.0
                late_mins = 0
                is_missing = False
                source = 'System'
                remarks = 'No biometric punch recorded' if selected_date <= today else ''
                is_manual = False

            if status_val == 'Holiday':
                holiday_count += 1
            elif status_val == 'Weekly Off':
                weekly_off_count += 1
            else:
                if status_val != 'Upcoming':
                    expected_count += 1
                if status_val == 'Present':
                    present_count += 1
                elif status_val == 'Late':
                    late_count += 1
                    present_count += 1
                elif status_val == 'Half Day':
                    half_day_count += 1
                elif status_val in ['On Leave', 'Half Day Leave']:
                    leave_count += 1
                elif status_val == 'Absent':
                    absent_count += 1

            if is_missing:
                missing_punch_count += 1

            items.append({
                'employeeId': emp.id,
                'employeeCode': emp.id,
                'employeeName': emp.name or emp.username,
                'username': emp.username,
                'department': emp.department_name or '',
                'designation': emp.designation or '',
                'email': emp.email or '',
                'mobile': emp.mobile or getattr(emp, 'phone', '') or '',
                'isActive': emp.is_active,
                'machineEmpCode': machine_code,
                'date': selected_date.isoformat(),
                'status': status_val,
                'firstIn': first_in,
                'lastOut': last_out,
                'punchCount': punch_count,
                'totalHours': total_hours,
                'lateMinutes': late_mins,
                'isMissingPunch': is_missing,
                'isManuallyApproved': is_manual,
                'workedOnHoliday': worked_on_holiday,
                'source': source,
                'remarks': remarks,
                'attendanceRecordId': rec.id if rec else None,
            })

        return Response({
            'date': selected_date.isoformat(),
            'totalEmployees': all_employees.count(),
            'expectedCount': expected_count,
            'isHoliday': bool(company_holiday) or (holiday_count > 0 and holiday_count == len(items)),
            'holidayName': company_holiday.holiday_name if company_holiday else (day_holidays[0].holiday_name if day_holidays and holiday_count == len(items) else ''),
            'holidayCount': holiday_count,
            'weeklyOffCount': weekly_off_count,
            'presentCount': present_count,
            'lateCount': late_count,
            'absentCount': absent_count,
            'halfDayCount': half_day_count,
            'leaveCount': leave_count,
            'missingPunchCount': missing_punch_count,
            'employees': items,
        })

    @action(detail=False, methods=['get'], url_path='monthly-sheet')
    def monthly_sheet(self, request):
        """
        Returns employee-wise monthly attendance statistics and day-by-day status matrix
        for ALL active ERP employees.
        """
        import calendar
        from datetime import date, timedelta
        today = date.today()
        month_param = request.query_params.get('month')
        year_param = request.query_params.get('year')
        month_year = request.query_params.get('month_year') or request.query_params.get('monthYear')

        if month_year and '-' in month_year:
            try:
                y, m = map(int, month_year.split('-')[:2])
                year, month = y, m
            except Exception:
                year, month = today.year, today.month
        elif month_param and year_param:
            year, month = int(year_param), int(month_param)
        else:
            year, month = today.year, today.month

        num_days = calendar.monthrange(year, month)[1]
        start_date = date(year, month, 1)
        end_date = date(year, month, num_days)

        mappings = {
            m.employee_id: m.machine_emp_code
            for m in BiometricEmployeeMapping.objects.filter(is_active=True)
        }

        records = AttendanceRecord.objects.filter(date__gte=start_date, date__lte=end_date)
        records_by_emp = {}
        for r in records:
            records_by_emp.setdefault(r.employee_id, {})[r.date.isoformat()] = r
        all_employees = attendance_staff(records_by_emp)

        holidays = {h.holiday_date.isoformat(): h.holiday_name for h in Holiday.objects.filter(holiday_date__gte=start_date, holiday_date__lte=end_date, is_optional=False)}

        leaves = LeaveRequest.objects.filter(status='Approved', from_date__lte=end_date, to_date__gte=start_date)
        leaves_by_emp = {}
        for l in leaves:
            curr = max(l.from_date, start_date)
            upto = min(l.to_date, end_date)
            while curr <= upto:
                leaves_by_emp.setdefault(l.employee_id, {})[curr.isoformat()] = l
                curr += timedelta(days=1)

        result_list = []
        overall_present = 0
        overall_absent = 0
        overall_late = 0
        overall_half_day = 0

        for emp in all_employees:
            emp_records = records_by_emp.get(emp.id, {})
            emp_leaves = leaves_by_emp.get(emp.id, {})
            machine_code = mappings.get(emp.id, '')

            p_count = 0
            l_count = 0
            a_count = 0
            hd_count = 0
            leave_count = 0
            wo_count = 0
            hol_count = 0
            tot_hours = 0.0
            missing_count = 0
            day_matrix = {}

            for day_num in range(1, num_days + 1):
                curr_date = date(year, month, day_num)
                d_str = curr_date.isoformat()
                is_sun = curr_date.weekday() == weekly_off_weekday()
                r = emp_records.get(d_str)
                l = emp_leaves.get(d_str)
                h = holidays.get(d_str)

                if h and not (r and r.status == 'Weekly Off'):
                    status_short = 'H'
                    hol_count += 1
                    if r:
                        tot_hours += float(r.total_hours or 0.0)
                elif r:
                    status_short = 'P'
                    if r.status == 'Late' or (r.late_minutes and r.late_minutes > 0):
                        status_short = 'L'
                        l_count += 1
                        p_count += 1
                    elif r.status == 'Half Day':
                        status_short = 'HD'
                        hd_count += 1
                    elif 'Leave' in r.status:
                        status_short = 'LV'
                        leave_count += 1
                    elif r.status == 'Absent':
                        status_short = 'A'
                        a_count += 1
                    else:
                        p_count += 1

                    tot_hours += float(r.total_hours or 0.0)
                    if r.is_missing_punch or (r.first_in and not r.last_out):
                        missing_count += 1
                elif l:
                    status_short = 'LV'
                    leave_count += 1
                elif h:
                    status_short = 'H'
                    hol_count += 1
                elif is_sun:
                    status_short = 'WO'
                    wo_count += 1
                else:
                    if curr_date <= today:
                        status_short = 'A'
                        a_count += 1
                    else:
                        status_short = '-'

                day_matrix[d_str] = status_short

            overall_present += p_count
            overall_absent += a_count
            overall_late += l_count
            overall_half_day += hd_count

            result_list.append({
                'employeeId': emp.id,
                'employeeCode': emp.id,
                'employeeName': emp.name or emp.username,
                'department': emp.department_name or '',
                'designation': emp.designation or '',
                'machineEmpCode': machine_code,
                'totalDays': num_days,
                'presentDays': p_count,
                'lateDays': l_count,
                'absentDays': a_count,
                'halfDays': hd_count,
                'leaveDays': leave_count,
                'weeklyOffs': wo_count,
                'holidays': hol_count,
                'totalHours': round(tot_hours, 2),
                'missingPunches': missing_count,
                'daysMap': day_matrix,
            })

        return Response({
            'monthYear': f"{year:04d}-{month:02d}",
            'month': month,
            'year': year,
            'totalDays': num_days,
            'totalEmployees': all_employees.count(),
            'summary': {
                'totalPresent': overall_present,
                'totalAbsent': overall_absent,
                'totalLate': overall_late,
                'totalHalfDay': overall_half_day,
            },
            'employees': result_list,
        })

    @action(detail=False, methods=['get'], url_path='count-report')
    def count_report(self, request):
        """Per-employee Late / Early Check-Out / WFH / PL-SL-CL / LWP counts for a date range (default: last 12 months)."""
        from datetime import datetime, date, timedelta
        from collections import defaultdict

        def parse(v):
            for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
                try:
                    return datetime.strptime((v or '').strip(), fmt).date()
                except ValueError:
                    pass
            return None

        today = date.today()
        end = parse(request.query_params.get('to_date') or request.query_params.get('toDate')) or today
        start = parse(request.query_params.get('from_date') or request.query_params.get('fromDate')) or (end - timedelta(days=365))
        if start > end:
            start, end = end, start

        attended = AttendanceRecord.objects.filter(date__gte=start, date__lte=end).values_list('employee_id', flat=True)
        users = attendance_staff(set(attended)).filter(deleted_at__isnull=True).exclude(username='e2e_admin')
        user = request.user
        if not (is_super_admin(user) or is_admin(user)):
            users = users.filter(department_name=user.department_name) if (is_department_manager(user) and user.department_name) else users.filter(id=user.id)
        users = list(users.order_by('first_name', 'username'))
        ids = {u.id for u in users}
        machine = {m.machine_emp_code: m.employee_id for m in BiometricEmployeeMapping.objects.filter(is_active=True)}

        counts = defaultdict(lambda: {'late': 0, 'early': 0, 'wfh': 0, 'leave': 0, 'lwp': 0})
        seen = set()
        for r in AttendanceRecord.objects.filter(date__gte=start, date__lte=end):
            eid = r.employee_id if r.employee_id in ids else machine.get(str(r.employee_id).replace('EMP-', ''), r.employee_id)
            if eid not in ids or (eid, r.date) in seen:
                continue
            seen.add((eid, r.date))
            if r.status == 'Late' or (r.late_minutes or 0) > 0:
                counts[eid]['late'] += 1
            if (r.early_checkout_minutes or 0) > 0:
                counts[eid]['early'] += 1
        unpaid_kw = _unpaid_keywords()
        for w in WFHRequest.objects.filter(status='Approved', from_date__lte=end, to_date__gte=start):
            if w.employee_id in ids:
                counts[w.employee_id]['wfh'] += (min(w.to_date, end) - max(w.from_date, start)).days + 1
        off = weekly_off_weekday()
        holidays = set(Holiday.objects.filter(holiday_date__gte=start, holiday_date__lte=end, is_optional=False).values_list('holiday_date', flat=True))
        for l in LeaveRequest.objects.filter(status='Approved', from_date__lte=end, to_date__gte=start):
            if l.employee_id not in ids:
                continue
            kind = _leave_kind(l.leave_name, unpaid_kw)
            cur, fin = max(l.from_date, start), min(l.to_date, end)
            while cur <= fin:
                if cur.weekday() != off and cur not in holidays:
                    counts[l.employee_id]['lwp' if kind == 'LWP' else 'leave'] += 1
                cur += timedelta(days=1)

        rows = []
        for u in users:
            c = counts[u.id]
            rows.append({'employeeId': u.id, 'name': u.name if getattr(u, 'name', '') else (f"{u.first_name} {u.last_name}".strip() or u.username),
                         'department': u.department_name or '', 'late': c['late'], 'earlyCheckOut': c['early'], 'wfh': c['wfh'],
                         'plSlCl': c['leave'], 'lwp': c['lwp']})
        totals = {'totalEmployees': len(rows), 'late': sum(r['late'] for r in rows), 'earlyCheckOut': sum(r['earlyCheckOut'] for r in rows),
                  'wfh': sum(r['wfh'] for r in rows), 'plSlCl': sum(r['plSlCl'] for r in rows), 'lwp': sum(r['lwp'] for r in rows)}
        return Response({'fromDate': start.isoformat(), 'toDate': end.isoformat(), 'totals': totals, 'employees': rows})

    @action(detail=False, methods=['get'], url_path='employee-detail')
    def employee_detail(self, request):
        """
        Returns complete Employee Master profile, mapped biometric code, monthly/date-range attendance history,
        KPI summary calculations, and raw punch logs for a given employee.
        Supports:
          - employee_id / employeeId
          - from_date & to_date (YYYY-MM-DD or DD/MM/YYYY)
          - month (1-12) & year (e.g. 2026)
        """
        import calendar
        from datetime import datetime, date, timedelta
        from django.db.models import Q

        emp_id = request.query_params.get('employee_id') or request.query_params.get('employeeId')
        if not emp_id:
            return Response({'error': 'employee_id parameter is required'}, status=status.HTTP_400_BAD_REQUEST)

        emp = User.objects.filter(id=emp_id).first() or User.objects.filter(username=emp_id).first()
        if not emp:
            return Response({'error': f'Employee with ID {emp_id} not found'}, status=status.HTTP_404_NOT_FOUND)

        today = date.today()

        # Parse date range
        from_str = request.query_params.get('from_date') or request.query_params.get('fromDate')
        to_str = request.query_params.get('to_date') or request.query_params.get('toDate')
        month_param = request.query_params.get('month')
        year_param = request.query_params.get('year')

        def parse_date_param(d_str):
            if not d_str: return None
            for fmt in ['%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y']:
                try:
                    return datetime.strptime(d_str.strip(), fmt).date()
                except ValueError:
                    continue
            return None

        start_date = parse_date_param(from_str)
        end_date = parse_date_param(to_str)

        if not start_date or not end_date:
            try:
                selected_year = int(year_param) if year_param else today.year
                selected_month = int(month_param) if month_param else today.month
                num_days = calendar.monthrange(selected_year, selected_month)[1]
                start_date = date(selected_year, selected_month, 1)
                end_date = date(selected_year, selected_month, num_days)
            except Exception:
                num_days = calendar.monthrange(today.year, today.month)[1]
                start_date = date(today.year, today.month, 1)
                end_date = date(today.year, today.month, num_days)

        if start_date > end_date:
            start_date, end_date = end_date, start_date

        # Active Shift Details
        shift = ShiftMaster.objects.filter(status='Active').first()
        shift_name = shift.shift_name if shift else 'Factory General Shift'
        shift_start = shift.start_time if shift else '09:00'
        shift_end = shift.end_time if shift else '18:00'

        # Biometric Mapping
        mapping = BiometricEmployeeMapping.objects.filter(employee=emp, is_active=True).first()
        machine_code = mapping.machine_emp_code if mapping else ''

        # Preload Attendance Records in Range
        rec_filter = Q(employee_id=emp.id)
        if machine_code:
            rec_filter |= Q(employee_id=f"EMP-{machine_code}") | Q(employee_id=machine_code)

        records = AttendanceRecord.objects.filter(
            rec_filter,
            date__gte=start_date,
            date__lte=end_date
        ).order_by('date')

        rec_map = {r.date: r for r in records}

        # Preload Holidays
        holidays = Holiday.objects.filter(
            holiday_date__gte=start_date,
            holiday_date__lte=end_date,
            is_optional=False,
        )
        holiday_map = {h.holiday_date: h.holiday_name for h in holidays}

        # Preload Approved Leaves
        leaves = LeaveRequest.objects.filter(
            employee_id=emp.id,
            status='Approved',
            from_date__lte=end_date,
            to_date__gte=start_date
        )
        leave_map = {}
        for l in leaves:
            l_start = l.from_date if isinstance(l.from_date, date) else parse_date_param(str(l.from_date))
            l_end = l.to_date if isinstance(l.to_date, date) else parse_date_param(str(l.to_date))
            if l_start and l_end:
                cur = max(l_start, start_date)
                fin = min(l_end, end_date)
                while cur <= fin:
                    leave_map[cur] = l.leave_name or 'Approved Leave'
                    cur += timedelta(days=1)

        # Approved work-from-home days
        wfh_days = set()
        for w in WFHRequest.objects.filter(employee_id=emp.id, status='Approved', from_date__lte=end_date, to_date__gte=start_date):
            cur = max(w.from_date, start_date)
            while cur <= min(w.to_date, end_date):
                wfh_days.add(cur)
                cur += timedelta(days=1)
        unpaid_kw = _unpaid_keywords()
        early_out_count = wfh_count = pl_count = lwp_count = late_in_count = 0

        # Preload Raw Punch Logs
        punch_filter = Q(erp_employee=emp)
        if machine_code:
            punch_filter |= Q(emp_code=machine_code)

        punch_logs = PunchLog.objects.filter(
            punch_filter,
            punch_date__gte=start_date,
            punch_date__lte=end_date
        ).order_by('-punch_datetime')

        # Generate Day-by-Day Calendar
        days = []
        present_count = 0
        absent_count = 0
        late_count = 0
        half_day_count = 0
        leave_count = 0
        weekly_off_count = 0
        holiday_count = 0
        working_days_count = 0
        total_working_hours = 0.0
        total_overtime_hours = 0.0
        missing_in_count = 0
        missing_out_count = 0

        curr_date = start_date
        while curr_date <= end_date:
            day_name = curr_date.strftime('%A')
            is_sunday = curr_date.weekday() == weekly_off_weekday()
            h_name = holiday_map.get(curr_date)
            l_name = leave_map.get(curr_date)
            rec = rec_map.get(curr_date)

            is_working_day = not is_sunday and not bool(h_name)
            if is_working_day:
                working_days_count += 1

            if rec:
                first_in = rec.first_in or rec.check_in or ''
                last_out = rec.last_out or rec.check_out or ''
                wh = float(rec.total_hours or 0.0)
                ot = float(rec.overtime_hours or 0.0)
                lm = rec.late_minutes or 0
                status_val = rec.status
                is_missing = rec.is_missing_punch or (curr_date < today and bool(first_in) and not bool(last_out))
                punch_count = rec.punch_count or (2 if first_in and last_out else (1 if first_in or last_out else 0))
                source = rec.source or 'eTimeOffice Machine'
                remarks = rec.remarks or ''

                if status_val == 'Present':
                    present_count += 1
                elif status_val == 'Late':
                    late_count += 1
                    present_count += 1
                elif status_val == 'Half Day':
                    half_day_count += 1
                    present_count += 1
                elif 'Leave' in status_val:
                    leave_count += 1
                elif status_val == 'Absent':
                    absent_count += 1
                else:
                    if first_in:
                        present_count += 1
                    else:
                        absent_count += 1

                total_working_hours += wh
                total_overtime_hours += ot

                if is_missing or (not first_in and last_out):
                    if not first_in: missing_in_count += 1
                    if not last_out: missing_out_count += 1

            elif l_name:
                status_val = 'On Leave'
                first_in = ''
                last_out = ''
                punch_count = 0
                wh = 0.0
                ot = 0.0
                lm = 0
                is_missing = False
                source = 'Leave System'
                remarks = l_name
                leave_count += 1

            elif h_name:
                status_val = 'Holiday'
                first_in = ''
                last_out = ''
                punch_count = 0
                wh = 0.0
                ot = 0.0
                lm = 0
                is_missing = False
                source = 'Holiday Master'
                remarks = h_name
                holiday_count += 1

            elif is_sunday:
                status_val = 'Weekly Off'
                first_in = ''
                last_out = ''
                punch_count = 0
                wh = 0.0
                ot = 0.0
                lm = 0
                is_missing = False
                source = 'Shift Roster'
                remarks = weekly_off_name()
                weekly_off_count += 1

            elif curr_date in wfh_days:
                status_val = 'WFH'
                first_in = ''
                last_out = ''
                punch_count = 0
                wh = 0.0
                ot = 0.0
                lm = 0
                is_missing = False
                source = 'WFH Request'
                remarks = 'Work from home (approved)'
                present_count += 1

            else:
                status_val = 'Absent' if curr_date <= today else 'Upcoming'
                first_in = ''
                last_out = ''
                punch_count = 0
                wh = 0.0
                ot = 0.0
                lm = 0
                is_missing = False
                source = 'System'
                remarks = 'No punch recorded' if curr_date <= today else ''
                if curr_date <= today:
                    absent_count += 1

            day_leave_name = l_name or (rec.remarks.replace('Approved Leave: ', '').split(' (')[0] if rec and 'Leave' in (rec.status or '') and rec.remarks else '')
            kind = _leave_kind(day_leave_name, unpaid_kw)
            early_mins = (rec.early_checkout_minutes or 0) if rec else 0
            is_late_day = bool(rec) and (rec.status == 'Late' or (rec.late_minutes or 0) > 0)
            is_wfh_day = curr_date in wfh_days
            if is_late_day: late_in_count += 1
            if early_mins > 0: early_out_count += 1
            if is_wfh_day: wfh_count += 1
            if kind == 'PL/SL/CL': pl_count += 1
            if kind == 'LWP': lwp_count += 1
            days.append({
                'isLate': is_late_day,
                'earlyCheckoutMinutes': early_mins,
                'isEarlyOut': early_mins > 0,
                'isWfh': is_wfh_day,
                'leaveKind': kind,
                'leaveName': day_leave_name,
                'date': curr_date.isoformat(),
                'dateFormatted': curr_date.strftime('%d/%m/%Y'),
                'dayName': day_name,
                'shift': shift_name,
                'shiftStartTime': shift_start,
                'shiftEndTime': shift_end,
                'firstIn': first_in,
                'lastOut': last_out,
                'punchCount': punch_count,
                'totalHours': round(wh, 2),
                'requiredHours': 8.0,
                'lateMinutes': lm,
                'overtimeHours': round(ot, 2),
                'status': status_val,
                'isWeeklyOff': is_sunday,
                'isHoliday': bool(h_name),
                'isLeave': bool(l_name),
                'leaveType': l_name or '',
                'isMissingPunch': is_missing,
                'source': source,
                'remarks': remarks,
                'recordId': rec.id if rec else None,
            })

            curr_date += timedelta(days=1)

        total_calendar_days = (end_date - start_date).days + 1

        return Response({
            'employee': {
                'id': emp.id,
                'code': emp.id,
                'name': emp.name or f"{emp.first_name} {emp.last_name}".strip() or emp.username,
                'username': emp.username,
                'email': emp.email,
                'mobile': emp.mobile or getattr(emp, 'phone', ''),
                'department': emp.department_name or '',
                'designation': emp.designation or '',
                'role': getattr(emp, 'role_name', ''),
                'status': 'Active' if emp.is_active else 'Inactive',
                'joiningDate': getattr(emp, 'joining_date', '') or '01/01/2024',
                'employmentType': getattr(emp, 'employment_type', '') or 'full_time',
                'workLocation': getattr(emp, 'work_location', '') or 'Main Factory, Vadodara',
                'shiftName': shift_name,
                'shiftStartTime': shift_start,
                'shiftEndTime': shift_end,
                'reportingManager': getattr(emp, 'reporting_manager_name', '') or 'General Management',
            },
            'biometricMapping': {
                'machineEmpCode': machine_code,
                'isMapped': bool(machine_code),
                'mappingId': mapping.id if mapping else None,
                'cardNo': getattr(mapping, 'device_card_no', '') if mapping else 'Default',
            },
            'period': {
                'fromDate': start_date.isoformat(),
                'toDate': end_date.isoformat(),
                'month': start_date.month,
                'year': start_date.year,
                'totalCalendarDays': total_calendar_days,
            },
            'summary': {
                'totalDays': total_calendar_days,
                'workingDays': working_days_count,
                'presentDays': present_count,
                'absentDays': absent_count,
                'lateDays': late_count,
                'halfDays': half_day_count,
                'leaveDays': leave_count,
                'weeklyOffDays': weekly_off_count,
                'holidays': holiday_count,
                'totalWorkingHours': round(total_working_hours, 2),
                'totalOvertimeHours': round(total_overtime_hours, 2),
                'missingInPunches': missing_in_count,
                'missingOutPunches': missing_out_count,
                'lateInDays': late_in_count,
                'earlyOutDays': early_out_count,
                'wfhDays': wfh_count,
                'plSlClDays': pl_count,
                'lwpDays': lwp_count,
            },
            'days': days,
            'attendanceRecords': AttendanceRecordSerializer(records, many=True).data,
            'punchLogs': PunchLogSerializer(punch_logs[:100], many=True).data,
        })


def _unpaid_keywords():
    from .models import PayrollSettings
    kw = PayrollSettings.load().unpaid_leave_keywords or ''
    return [k.strip().lower() for k in kw.split(',') if k.strip()]


def _leave_kind(leave_name, unpaid_kw):
    """'LWP' for unpaid leave, 'PL/SL/CL' for every paid leave, '' when there is no leave."""
    if not leave_name:
        return ''
    low = leave_name.lower()
    return 'LWP' if any(k in low for k in unpaid_kw) else 'PL/SL/CL'


class LeaveRequestViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = LeaveRequest.objects.all().order_by('-id')
    serializer_class = LeaveRequestSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['leave_number', 'employee_name', 'department', 'leave_name']
    filterset_fields = ['status', 'employee_id']

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return LeaveRequest.objects.none()
        if is_super_admin(user) or is_admin(user):
            qs = LeaveRequest.objects.all().order_by('-id')
        elif is_department_manager(user):
            dept_name = getattr(user, 'department_name', '')
            qs = (LeaveRequest.objects.filter(department__iexact=dept_name) if dept_name else LeaveRequest.objects.filter(employee_id=user.id)).order_by('-id')
        else:
            qs = LeaveRequest.objects.filter(employee_id=user.id).order_by('-id')
        p = self.request.query_params
        if p.get('status'):
            qs = qs.filter(status__iexact=p['status'])
        if p.get('employee_id') or p.get('employeeId'):
            qs = qs.filter(employee_id=p.get('employee_id') or p.get('employeeId'))
        if p.get('leave_type_id') or p.get('leaveTypeId'):
            qs = qs.filter(leave_type_id=p.get('leave_type_id') or p.get('leaveTypeId'))
        return qs

    def get_object(self):
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        filter_kwargs = {self.lookup_field: self.kwargs[lookup_url_kwarg]}
        obj = LeaveRequest.objects.filter(**filter_kwargs).first()
        if not obj:
            from rest_framework.exceptions import NotFound
            raise NotFound("Leave request not found.")
        user = self.request.user
        if not (is_super_admin(user) or is_admin(user)):
            if is_department_manager(user):
                dept_name = getattr(user, 'department_name', '')
                if obj.employee_id in routed_ids(user):
                    return obj
                if dept_name and obj.department.lower() != dept_name.lower() and obj.employee_id != user.id:
                    from rest_framework.exceptions import PermissionDenied
                    raise PermissionDenied("You do not have permission to access leave requests outside your department.")
            else:
                if obj.employee_id != user.id and obj.employee_id not in routed_ids(user):
                    from rest_framework.exceptions import PermissionDenied
                    raise PermissionDenied("You do not have permission to access another employee's leave request.")
        return obj

    def create(self, request, *args, **kwargs):
        from datetime import datetime, date, timedelta
        user = request.user
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)

        # Derive employee identity
        emp_id = user.id
        emp_name = user.name or f"{user.first_name} {user.last_name}".strip() or user.username
        dept = user.department_name or (user.department.name if user.department else 'General')

        target_emp_id = data.get('employeeId') or data.get('employee_id')
        if target_emp_id and target_emp_id != emp_id:
            if is_super_admin(user) or is_admin(user) or is_department_manager(user):
                target_user = User.objects.filter(id=target_emp_id).first()
                if target_user:
                    emp_id = target_user.id
                    emp_name = target_user.name or f"{target_user.first_name} {target_user.last_name}".strip() or target_user.username
                    dept = target_user.department_name or dept
            else:
                return Response({'error': 'Cannot apply leave on behalf of another employee.'}, status=status.HTTP_403_FORBIDDEN)

        data['employee_id'] = emp_id
        data['employee_name'] = emp_name
        data['department'] = dept

        from_date_str = data.get('fromDate') or data.get('from_date')
        to_date_str = data.get('toDate') or data.get('to_date')
        if not from_date_str or not to_date_str:
            return Response({'error': 'From Date and To Date are required.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            from_dt = datetime.strptime(str(from_date_str)[:10], '%Y-%m-%d').date()
            to_dt = datetime.strptime(str(to_date_str)[:10], '%Y-%m-%d').date()
        except ValueError:
            return Response({'error': 'Invalid date format. Use YYYY-MM-DD.'}, status=status.HTTP_400_BAD_REQUEST)

        if to_dt < from_dt:
            return Response({'error': 'To Date cannot be before From Date.'}, status=status.HTTP_400_BAD_REQUEST)

        data['from_date'] = str(from_dt)
        data['to_date'] = str(to_dt)

        # 1. Overlap validation
        overlapping = LeaveRequest.objects.filter(
            employee_id=emp_id,
            status__in=['Pending', 'Approved', 'Pending Manager'],
            from_date__lte=to_dt,
            to_date__gte=from_dt
        ).first()
        if overlapping:
            return Response({
                'error': f"You already have an existing {overlapping.status} leave ({overlapping.leave_number}) overlapping from {overlapping.from_date} to {overlapping.to_date}."
            }, status=status.HTTP_400_BAD_REQUEST)

        # 2. Working days calculation (exclude the weekly off & holidays)
        is_half_day = bool(data.get('isHalfDay') or data.get('is_half_day') or False)
        if is_half_day:
            calculated_days = 0.5
        else:
            curr = from_dt
            working_days_count = 0
            holidays = set(Holiday.objects.filter(holiday_date__gte=from_dt, holiday_date__lte=to_dt, is_optional=False).values_list('holiday_date', flat=True))
            while curr <= to_dt:
                if curr.weekday() != weekly_off_weekday() and curr not in holidays:
                    working_days_count += 1
                curr += timedelta(days=1)
            calculated_days = float(working_days_count)

        if calculated_days <= 0:
            return Response({'error': 'Selected date range contains only holidays or non-working days.'}, status=status.HTTP_400_BAD_REQUEST)

        data['number_of_days'] = calculated_days

        # 3. Leave type & balance check (always resolve LT id & auto-seed balance if missing)
        lt_id = data.get('leaveTypeId') or data.get('leave_type_id') or ''
        lt_name = data.get('leaveName') or data.get('leave_name') or ''
        lt = _resolve_leave_type(lt_id, lt_name) or LeaveType.objects.filter(status__iexact='Active').first()
        if lt:
            data['leave_type_id'] = lt.id
            data['leave_name'] = lt.leave_name
        else:
            data['leave_name'] = lt_name or 'Casual Leave'

        bal = _ensure_leave_balance(emp_id, emp_name, dept, lt)
        if bal and float(bal.total_credited or 0) > 0:
            if float(bal.available_balance) < calculated_days:
                return Response({
                    'error': f"Insufficient leave balance for {bal.leave_name}. Available: {bal.available_balance} days, Requested: {calculated_days} days."
                }, status=status.HTTP_400_BAD_REQUEST)

        from django.db import transaction
        with transaction.atomic():
            serializer = self.get_serializer(data=data)
            serializer.is_valid(raise_exception=True)
            leave = serializer.save()

            if bal:
                from decimal import Decimal
                bal.pending_approval = Decimal(str(bal.pending_approval or 0)) + Decimal(str(calculated_days))
                bal.recalculate()

        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='approve')
    def approve_leave(self, request, pk=None):
        leave = self.get_object()
        user = request.user

        # Strict Self-Approval Prevention
        if user.id == leave.employee_id:
            return Response({'error': 'Self-approval of leave requests is strictly prohibited.'}, status=status.HTTP_403_FORBIDDEN)

        # Permission check
        denied = refusal(user, find_user(leave.employee_id), is_admin(user) or is_department_manager(user) or getattr(user, 'can_approve_leaves', False),
                         'You do not have permission to approve leave requests.')
        if denied:
            return denied

        if (leave.status or '').lower() != 'pending':
            return Response({'error': f'Leave request is already {leave.status}.'}, status=status.HTTP_400_BAD_REQUEST)

        from django.db import transaction
        from decimal import Decimal
        with transaction.atomic():
            leave = LeaveRequest.objects.select_for_update().get(pk=leave.pk)
            if (leave.status or '').lower() != 'pending':
                return Response({'error': f'Leave request is already {leave.status}.'}, status=status.HTTP_400_BAD_REQUEST)
            leave.status = 'Approved'
            approver_name = user.name or f"{user.first_name} {user.last_name}".strip() or user.username
            leave.approved_by = approver_name
            leave.approved_date = timezone.now().date()
            remarks = request.data.get('remarks') or request.data.get('managerRemarks') or request.data.get('manager_remarks') or ''
            if remarks:
                leave.manager_remarks = remarks
            lt = _resolve_leave_type(leave.leave_type_id, leave.leave_name)
            if lt and not leave.leave_type_id:
                leave.leave_type_id = lt.id
            leave.save()

            # Deduct from LeaveBalance (auto-create if missing)
            bal = _ensure_leave_balance(leave.employee_id, leave.employee_name, leave.department, lt)
            if bal:
                num = Decimal(str(leave.number_of_days or 0))
                bal.pending_approval = max(Decimal('0.0'), Decimal(str(bal.pending_approval or 0)) - num)
                bal.used = Decimal(str(bal.used or 0)) + num
                bal.recalculate()

        # Update attendance records for each working day in the range
        from datetime import timedelta
        curr = leave.from_date
        while curr <= leave.to_date:
            if curr.weekday() != weekly_off_weekday():  # not the weekly off
                att_rec, _ = AttendanceRecord.objects.get_or_create(
                    employee_id=leave.employee_id,
                    date=curr,
                    defaults={
                        'employee_name': leave.employee_name,
                        'department': leave.department,
                        'status': 'Half Day Leave' if leave.is_half_day else 'On Leave',
                        'remarks': f"Approved Leave: {leave.leave_name} ({leave.leave_number})"
                    }
                )
                if att_rec.status not in ['Present', 'Late']:
                    att_rec.status = 'Half Day Leave' if leave.is_half_day else 'On Leave'
                    att_rec.remarks = f"Approved Leave: {leave.leave_name} ({leave.leave_number})"
                    att_rec.save()
            curr += timedelta(days=1)

        return Response(LeaveRequestSerializer(leave).data)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject_leave(self, request, pk=None):
        leave = self.get_object()
        user = request.user

        # Self-action block
        if user.id == leave.employee_id:
            return Response({'error': 'Self-action on leave requests is prohibited.'}, status=status.HTTP_403_FORBIDDEN)

        denied = refusal(user, find_user(leave.employee_id), is_admin(user) or is_department_manager(user) or getattr(user, 'can_approve_leaves', False),
                         'You do not have permission to reject leave requests.')
        if denied:
            return denied

        if (leave.status or '').lower() != 'pending':
            return Response({'error': f'Leave request is already {leave.status}.'}, status=status.HTTP_400_BAD_REQUEST)

        from django.db import transaction
        from decimal import Decimal
        with transaction.atomic():
            leave = LeaveRequest.objects.select_for_update().get(pk=leave.pk)
            leave.status = 'Rejected'
            approver_name = user.name or f"{user.first_name} {user.last_name}".strip() or user.username
            leave.approved_by = approver_name
            leave.approved_date = timezone.now().date()
            remarks = request.data.get('remarks') or request.data.get('managerRemarks') or request.data.get('manager_remarks') or ''
            if remarks:
                leave.manager_remarks = remarks
            lt = _resolve_leave_type(leave.leave_type_id, leave.leave_name)
            if lt and not leave.leave_type_id:
                leave.leave_type_id = lt.id
            leave.save()

            # Restore LeaveBalance
            bal = _ensure_leave_balance(leave.employee_id, leave.employee_name, leave.department, lt)
            if bal:
                num = Decimal(str(leave.number_of_days or 0))
                bal.pending_approval = max(Decimal('0.0'), Decimal(str(bal.pending_approval or 0)) - num)
                bal.recalculate()

        return Response(LeaveRequestSerializer(leave).data)


class WFHRequestViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = WFHRequest.objects.all().order_by('-id')
    serializer_class = WFHRequestSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['wfh_number', 'employee_name']
    filterset_fields = ['status', 'employee_id']

    @action(detail=True, methods=['post'], url_path='approve')
    def approve_wfh(self, request, pk=None):
        wfh = self.get_object()
        user = request.user
        denied = refusal(user, find_user(wfh.employee_id), _is_hr_privileged(user) and (str(wfh.employee_id) != str(user.id) or is_admin(user)),
                         'You do not have permission to approve work from home requests.')
        if denied:
            return denied
        wfh.status = 'Approved'
        wfh.save()
        return Response(WFHRequestSerializer(wfh).data)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject_wfh(self, request, pk=None):
        wfh = self.get_object()
        user = request.user
        denied = refusal(user, find_user(wfh.employee_id), _is_hr_privileged(user) and (str(wfh.employee_id) != str(user.id) or is_admin(user)),
                         'You do not have permission to reject work from home requests.')
        if denied:
            return denied
        wfh.status = 'Rejected'
        wfh.save()
        return Response(WFHRequestSerializer(wfh).data)


def _is_hr_privileged(user):
    """Super admin / admin / department manager / users with attendance-management flag."""
    return bool(
        is_super_admin(user) or is_admin(user) or is_department_manager(user)
        or getattr(user, 'can_manage_attendance', False)
    )


def _routed_object(view):
    """The request being approved / rejected, when its employee sends approvals to this user."""
    if view.action and view.action.startswith(('approve', 'reject')):
        ids = routed_ids(view.request.user)
        if ids:
            return view.queryset.model.objects.filter(pk=view.kwargs.get('pk'), employee_id__in=ids).first()
    return None


def _force_own_identity(request, data):
    """Non-privileged users can only create records for themselves."""
    user = request.user
    data = data.copy() if hasattr(data, 'copy') else dict(data)
    if _is_hr_privileged(user):
        return data
    for k in ('employeeId', 'employee_id'):
        data.pop(k, None)
    data['employee_id'] = user.id
    data['employee_name'] = (
        getattr(user, 'name', '') or f"{user.first_name} {user.last_name}".strip() or user.username
    )
    return data


class MissedPunchRequestViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = MissedPunchRequest.objects.all().order_by('-id')
    serializer_class = MissedPunchRequestSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['request_number', 'employee_name']
    filterset_fields = ['status', 'employee_id']

    def get_object(self):
        return _routed_object(self) or super().get_object()

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return MissedPunchRequest.objects.none()
        if is_super_admin(user) or is_admin(user):
            return MissedPunchRequest.objects.all().order_by('-id')
        if is_department_manager(user):
            dept_name = getattr(user, 'department_name', '')
            return (MissedPunchRequest.objects.filter(employee_id__in=User.objects.filter(department_name__iexact=dept_name).values_list('id', flat=True)) if dept_name else MissedPunchRequest.objects.filter(employee_id=user.id)).order_by('-id')
        return MissedPunchRequest.objects.filter(employee_id=user.id).order_by('-id')

    def create(self, request, *args, **kwargs):
        data = _force_own_identity(request, request.data)
        if not _is_hr_privileged(request.user):
            data['status'] = 'Pending'
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='approve')
    def approve_missed_punch(self, request, pk=None):
        mp = self.get_object()
        user = request.user
        denied = refusal(user, find_user(mp.employee_id), _is_hr_privileged(user),
                         'You do not have permission to approve missed punch requests.')
        if denied:
            return denied
        if mp.employee_id == user.id and not (is_super_admin(user) or is_admin(user)):
            return Response({'error': 'You cannot approve your own missed punch request.'}, status=status.HTTP_403_FORBIDDEN)
        if mp.status != 'Pending':
            return Response({'error': f'Request is already {mp.status}.'}, status=status.HTTP_400_BAD_REQUEST)

        mp.status = 'Approved'
        mp.save()

        att, _ = AttendanceRecord.objects.get_or_create(
            employee_id=mp.employee_id,
            date=mp.date,
            defaults={
                'employee_name': mp.employee_name,
                'department': 'General',
                'status': 'Present',
                'remarks': f"Missed Punch Approved: {mp.request_number}"
            }
        )
        if mp.missing_punch_type in ['Check-In', 'check_in', 'In']:
            att.check_in = att.first_in = mp.requested_time
        else:
            att.check_out = att.last_out = mp.requested_time

        if att.check_in and att.check_out:
            try:
                from datetime import datetime
                t_in = datetime.strptime(att.check_in, '%H:%M')
                t_out = datetime.strptime(att.check_out, '%H:%M')
                diff = (t_out - t_in).total_seconds() / 3600.0
                if diff > 0:
                    att.total_hours = round(diff, 2)
            except Exception:
                pass
        att.status = 'Present'
        att.is_manually_approved = True
        att.is_missing_punch = False
        att.save()

        return Response(MissedPunchRequestSerializer(mp).data)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject_missed_punch(self, request, pk=None):
        mp = self.get_object()
        user = request.user
        denied = refusal(user, find_user(mp.employee_id), _is_hr_privileged(user),
                         'You do not have permission to reject missed punch requests.')
        if denied:
            return denied
        mp.status = 'Rejected'
        mp.save()
        return Response(MissedPunchRequestSerializer(mp).data)


class AttendanceRegularizationViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = AttendanceRegularization.objects.all().order_by('-id')
    serializer_class = AttendanceRegularizationSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['regularization_no', 'employee_name']
    filterset_fields = ['status', 'employee_id']

    def get_object(self):
        return _routed_object(self) or super().get_object()

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return AttendanceRegularization.objects.none()
        if is_super_admin(user) or is_admin(user):
            qs = AttendanceRegularization.objects.all().order_by('-date', '-id')
        elif is_department_manager(user):
            dept_name = getattr(user, 'department_name', '')
            qs = (AttendanceRegularization.objects.filter(employee_id__in=User.objects.filter(department_name__iexact=dept_name).values_list('id', flat=True)) if dept_name else AttendanceRegularization.objects.filter(employee_id=user.id)).order_by('-date', '-id')
        else:
            qs = AttendanceRegularization.objects.filter(employee_id=user.id).order_by('-date', '-id')
        p = self.request.query_params
        if p.get('status'):
            qs = qs.filter(status__iexact=p['status'])
        if p.get('employee_id') or p.get('employeeId'):
            qs = qs.filter(employee_id=p.get('employee_id') or p.get('employeeId'))
        if p.get('date'):
            qs = qs.filter(date=p['date'])
        return qs

    def create(self, request, *args, **kwargs):
        import uuid
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        user = request.user
        emp_id = data.get('employee_id') or data.get('employeeId') or user.id
        if not _is_hr_privileged(user):
            emp_id = user.id
        emp = User.objects.filter(id=emp_id).first()
        emp_name = (emp.name or f'{emp.first_name} {emp.last_name}'.strip() or emp.username) if emp else (user.name or user.username)
        token = uuid.uuid4().hex[:6].upper()
        year = timezone.now().year
        data['id'] = data.get('id') or f'REG-{year}-{token}'
        data['regularization_no'] = data.get('regularization_no') or data.get('regularizationNo') or f'REG-{year}-{token}'
        data['employee_id'] = emp_id
        data['employee_name'] = data.get('employee_name') or data.get('employeeName') or emp_name
        data['original_status'] = data.get('original_status') or data.get('originalStatus') or 'Absent'
        data['requested_status'] = data.get('requested_status') or data.get('requestedStatus') or 'Present'
        data['corrected_check_in'] = data.get('corrected_check_in') or data.get('correctedCheckIn') or ''
        data['corrected_check_out'] = data.get('corrected_check_out') or data.get('correctedCheckOut') or ''
        data['status'] = 'Pending'
        ser = self.get_serializer(data=data)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='approve')
    def approve_regularization(self, request, pk=None):
        reg = self.get_object()
        user = request.user
        if str(user.id) == str(reg.employee_id) and not is_super_admin(user):
            return Response({'error': 'Self-approval of regularization requests is prohibited.'}, status=status.HTTP_403_FORBIDDEN)
        denied = refusal(user, find_user(reg.employee_id), _is_hr_privileged(user),
                         'You do not have permission to approve regularization requests.')
        if denied:
            return denied
        if (reg.status or '').lower() != 'pending':
            return Response({'error': f'Regularization request is already {reg.status}.'}, status=status.HTTP_400_BAD_REQUEST)

        reg.status = 'Approved'
        reg.save()

        att, _ = AttendanceRecord.objects.get_or_create(
            employee_id=reg.employee_id,
            date=reg.date,
            defaults={
                'employee_name': reg.employee_name,
                'department': 'General',
                'status': reg.requested_status or 'Present',
                'check_in': reg.corrected_check_in,
                'check_out': reg.corrected_check_out,
                'remarks': f"Regularized: {reg.regularization_no} - {reg.reason}"
            }
        )
        if reg.corrected_check_in:
            att.check_in = att.first_in = reg.corrected_check_in
        if reg.corrected_check_out:
            att.check_out = att.last_out = reg.corrected_check_out
        att.is_manually_approved = True
        att.is_missing_punch = False
        att.status = reg.requested_status or 'Present'
        att.remarks = f"Regularized: {reg.regularization_no} - {reg.reason}"

        if att.check_in and att.check_out:
            try:
                from datetime import datetime
                t_in = datetime.strptime(att.check_in, '%H:%M')
                t_out = datetime.strptime(att.check_out, '%H:%M')
                diff = (t_out - t_in).total_seconds() / 3600.0
                if diff > 0:
                    att.total_hours = round(diff, 2)
            except Exception:
                pass
        att.save()

        return Response(AttendanceRegularizationSerializer(reg).data)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject_regularization(self, request, pk=None):
        reg = self.get_object()
        user = request.user
        if str(user.id) == str(reg.employee_id) and not is_super_admin(user):
            return Response({'error': 'Self-action on regularization requests is prohibited.'}, status=status.HTTP_403_FORBIDDEN)
        denied = refusal(user, find_user(reg.employee_id), _is_hr_privileged(user),
                         'You do not have permission to reject regularization requests.')
        if denied:
            return denied
        if (reg.status or '').lower() != 'pending':
            return Response({'error': f'Regularization request is already {reg.status}.'}, status=status.HTTP_400_BAD_REQUEST)
        remarks = str(request.data.get('remarks') or request.data.get('reason') or '').strip()
        if remarks:
            reg.reason = f'{reg.reason} [Rejected: {remarks}]'
        reg.status = 'Rejected'
        reg.save()
        return Response(AttendanceRegularizationSerializer(reg).data)


class OvertimeRecordViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = OvertimeRecord.objects.all().order_by('-id')
    serializer_class = OvertimeRecordSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['overtime_no', 'employee_name']
    filterset_fields = ['status', 'employee_id']

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return OvertimeRecord.objects.none()
        if is_super_admin(user) or is_admin(user):
            return OvertimeRecord.objects.all().order_by('-id')
        if is_department_manager(user):
            dept_name = getattr(user, 'department_name', '')
            qs = OvertimeRecord.objects.filter(department__iexact=dept_name) if dept_name else OvertimeRecord.objects.filter(employee_id=user.id)
            return qs.order_by('-id')
        return OvertimeRecord.objects.filter(employee_id=user.id).order_by('-id')

    def create(self, request, *args, **kwargs):
        data = _force_own_identity(request, request.data)
        if not _is_hr_privileged(request.user):
            data['status'] = 'Pending'
            data['approved_by'] = ''
            data.pop('approvedBy', None)
            data['overtime_amount'] = 0
            data.pop('overtimeAmount', None)
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def get_object(self):
        return _routed_object(self) or super().get_object()

    def _deny_decision(self, request, ot):
        user = request.user
        denied = refusal(user, find_user(ot.employee_id), _is_hr_privileged(user),
                         'You do not have permission to decide overtime requests.')
        if denied:
            return denied
        if ot.employee_id == user.id and not (is_super_admin(user) or is_admin(user)):
            return Response({'error': 'You cannot approve or reject your own overtime.'}, status=status.HTTP_403_FORBIDDEN)
        return None

    @action(detail=True, methods=['post'], url_path='approve')
    def approve_overtime(self, request, pk=None):
        ot = self.get_object()
        denied = self._deny_decision(request, ot)
        if denied:
            return denied
        ot.status = 'Approved'
        ot.approved_by = request.data.get('approved_by') or request.data.get('approvedBy') or 'HR Manager'
        ot.save()
        return Response(OvertimeRecordSerializer(ot).data)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject_overtime(self, request, pk=None):
        ot = self.get_object()
        denied = self._deny_decision(request, ot)
        if denied:
            return denied
        ot.status = 'Rejected'
        ot.save()
        return Response(OvertimeRecordSerializer(ot).data)


class EarlyCheckoutRequestViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EarlyCheckoutRequest.objects.all().order_by('-id')
    serializer_class = EarlyCheckoutRequestSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['request_number', 'employee_name']
    filterset_fields = ['status', 'employee_id']

    @action(detail=True, methods=['post'], url_path='approve')
    def approve_early_checkout(self, request, pk=None):
        eco = self.get_object()
        user = request.user
        denied = refusal(user, find_user(eco.employee_id), _is_hr_privileged(user) and (str(eco.employee_id) != str(user.id) or is_admin(user)),
                         'You do not have permission to approve early checkout requests.')
        if denied:
            return denied
        eco.status = 'Approved'
        eco.save()
        return Response(EarlyCheckoutRequestSerializer(eco).data)

    @action(detail=True, methods=['post'], url_path='reject')
    def reject_early_checkout(self, request, pk=None):
        eco = self.get_object()
        user = request.user
        denied = refusal(user, find_user(eco.employee_id), _is_hr_privileged(user) and (str(eco.employee_id) != str(user.id) or is_admin(user)),
                         'You do not have permission to reject early checkout requests.')
        if denied:
            return denied
        eco.status = 'Rejected'
        eco.save()
        return Response(EarlyCheckoutRequestSerializer(eco).data)


class SalaryComponentViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = SalaryComponent.objects.all().order_by('-id')
    serializer_class = SalaryComponentSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['component_code', 'component_name']
    filterset_fields = ['status', 'component_type']


# Payroll + salary structures live in payroll_views.py (real calculation engine)
from .payroll_views import SalaryStructureViewSet, PayrollRecordViewSet  # noqa: E402,F401


class EmployeeAdvanceLoanViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeeAdvanceLoan.objects.all().order_by('-id')
    serializer_class = EmployeeAdvanceLoanSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['loan_number', 'employee_name', 'department']
    filterset_fields = ['status', 'employee_id']


class ReimbursementExpenseViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ReimbursementExpense.objects.all().order_by('-id')
    serializer_class = ReimbursementExpenseSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['reimbursement_no', 'employee_name', 'category']
    filterset_fields = ['status', 'employee_id']


class EmployeeOnboardingViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeeOnboarding.objects.all().order_by('-created_at', '-id')
    serializer_class = EmployeeOnboardingSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['candidate_name', 'email', 'mobile', 'department', 'designation']
    filterset_fields = ['status', 'department']

    @action(detail=True, methods=['post'], url_path='complete')
    def complete_onboarding(self, request, pk=None):
        onb = self.get_object()
        onb.status = 'Completed'
        onb.save()
        return Response(EmployeeOnboardingSerializer(onb).data)


class EmployeeTransferViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeeTransfer.objects.all().order_by('-id')
    serializer_class = EmployeeTransferSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['employee_name', 'from_department', 'to_department']
    filterset_fields = ['status']


class EmployeePromotionViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeePromotion.objects.all().order_by('-id')
    serializer_class = EmployeePromotionSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['employee_name', 'old_designation', 'new_designation']
    filterset_fields = ['status']


class EmployeeExitViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeeExit.objects.all().order_by('-id')
    serializer_class = EmployeeExitSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['employee_name', 'department', 'designation']
    filterset_fields = ['status']


class HolidayViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = Holiday.objects.all().order_by('-created_at', '-id')
    serializer_class = HolidaySerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['holiday_name', 'holiday_type', 'financial_year']
    filterset_fields = ['holiday_type', 'financial_year', 'is_optional']

    def perform_create(self, serializer):
        req_id = serializer.validated_data.get('id') or self.request.data.get('id')
        if not req_id:
            count = Holiday.all_objects.count() + 1
            req_id = f"HOL-2026-{count:02d}"
        serializer.save(id=req_id)


class EmployeeAppraisalViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EmployeeAppraisal.objects.all().order_by('-created_at', '-id')
    serializer_class = EmployeeAppraisalSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['appraisal_number', 'employee_id', 'employee_name', 'department', 'cycle_period']
    filterset_fields = ['status', 'department', 'cycle_period', 'employee_id']

    def perform_create(self, serializer):
        req_id = serializer.validated_data.get('id') or self.request.data.get('id')
        appraisal_no = serializer.validated_data.get('appraisal_number') or self.request.data.get('appraisalNumber')
        if not req_id or not appraisal_no:
            count = EmployeeAppraisal.all_objects.count() + 1
            if not req_id:
                req_id = f"APR-2026-{count:03d}"
            if not appraisal_no:
                appraisal_no = f"APR-2026-{count:03d}"
        serializer.save(id=req_id, appraisal_number=appraisal_no)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        appraisal = self.get_object()
        appraisal.status = 'Approved'
        appraisal.save()
        return Response(self.get_serializer(appraisal).data)

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        appraisal = self.get_object()
        appraisal.status = 'Rejected'
        appraisal.save()
        return Response(self.get_serializer(appraisal).data)


class EmployeeDashboardView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from datetime import date, datetime
        import calendar
        from apps.projects.models import ProjectTask
        from apps.core.models import Notification

        user = request.user
        emp_id = request.query_params.get('employee_id') or request.query_params.get('employeeId') or user.id

        # Scope checking
        if emp_id != user.id and not (is_super_admin(user) or is_admin(user) or is_department_manager(user)):
            return Response({'error': 'Unauthorized to view another employee dashboard.'}, status=status.HTTP_403_FORBIDDEN)

        target_user = User.objects.filter(id=emp_id).first() or user
        today = date.today()

        # 1. Profile Details
        profile_data = {
            'id': target_user.id,
            'name': target_user.name or f"{target_user.first_name} {target_user.last_name}".strip() or target_user.username,
            'username': target_user.username,
            'email': target_user.email,
            'department': target_user.department_name or (target_user.department.name if target_user.department else 'General'),
            'designation': target_user.designation or 'Staff',
            'roleType': getattr(target_user, 'role_type', 'employee'),
            'workLocation': getattr(target_user, 'work_location', 'Main Plant & Works'),
            'avatar': getattr(target_user, 'avatar', None),
        }

        # 2. Today's Attendance
        today_att = AttendanceRecord.objects.filter(employee_id=emp_id, date=today).first()
        today_att_data = {
            'date': today.isoformat(),
            'checkIn': today_att.check_in if today_att else None,
            'checkOut': today_att.check_out if today_att else None,
            'totalHours': float(today_att.total_hours) if today_att else 0.0,
            'lateMinutes': today_att.late_minutes if today_att else 0,
            'status': today_att.status if today_att else 'Not Punched Today',
            'shiftName': today_att.shift_name if today_att else 'General Day Shift (09:00 - 18:00)',
            'canCheckIn': not (today_att and today_att.check_in),
            'canCheckOut': bool(today_att and today_att.check_in and not today_att.check_out),
        }

        # 3. Monthly Attendance Summary
        start_month = date(today.year, today.month, 1)
        month_records = AttendanceRecord.objects.filter(employee_id=emp_id, date__gte=start_month, date__lte=today)
        present_count = month_records.filter(status__in=['Present', 'Late']).count()
        late_count = month_records.filter(late_minutes__gt=0).count()
        total_month_hours = sum(float(r.total_hours or 0) for r in month_records)
        monthly_summary = {
            'month': today.strftime('%B %Y'),
            'presentDays': present_count,
            'lateDays': late_count,
            'absentDays': month_records.filter(status='Absent').count(),
            'totalHours': round(total_month_hours, 2),
            'attendanceRate': round((present_count / max(1, today.day)) * 100, 1)
        }

        # 4. Leave Balances
        balances = LeaveBalance.objects.filter(employee_id=emp_id, financial_year='2026-2027')
        leave_balances_data = LeaveBalanceSerializer(balances, many=True).data

        # 5. Pending Leaves
        pending_leaves = LeaveRequest.objects.filter(employee_id=emp_id, status__in=['Pending', 'Pending Manager'])[:5]
        pending_leaves_data = LeaveRequestSerializer(pending_leaves, many=True).data

        # 6. Tasks Breakdown
        user_tasks = ProjectTask.objects.filter(assigned_to_id=emp_id)
        due_today_str = today.strftime('%Y-%m-%d')
        total_tasks = user_tasks.count()
        completed_tasks = user_tasks.filter(status__in=['Completed', 'completed']).count()
        in_progress_tasks = user_tasks.filter(status__in=['In Progress', 'in_progress', 'Accepted']).count()
        due_today_tasks = user_tasks.filter(due_date=due_today_str).exclude(status__in=['Completed', 'completed']).count()
        overdue_tasks = user_tasks.filter(due_date__lt=due_today_str).exclude(due_date='').exclude(status__in=['Completed', 'completed']).count()

        tasks_summary = {
            'totalAssigned': total_tasks,
            'inProgress': in_progress_tasks,
            'dueToday': due_today_tasks,
            'overdue': overdue_tasks,
            'completed': completed_tasks,
            'recentTasks': [
                {
                    'id': t.id,
                    'taskNumber': t.task_number,
                    'title': t.title,
                    'status': t.status,
                    'priority': t.priority,
                    'progressPercent': t.progress_percent,
                    'dueDate': t.due_date,
                    'isOverdue': bool(t.due_date and t.due_date < due_today_str and t.status not in ['Completed', 'completed'])
                } for t in user_tasks.order_by('-updated_at')[:8]
            ]
        }

        # 7. Notifications
        notifs = Notification.objects.filter(is_read=False)[:5]
        notifications_data = [
            {
                'id': n.id,
                'title': n.title,
                'message': n.message,
                'type': n.type,
                'priority': n.priority,
                'linkUrl': n.link_url,
                'createdAt': n.timestamp.strftime('%Y-%m-%d %H:%M') if n.timestamp else ''
            } for n in notifs
        ]

        # 8. Effective Permissions & Module Shortcuts
        eff_perms = compute_effective_permissions(target_user)
        module_shortcuts = []
        module_route_map = {
            'crm': {'label': 'CRM & Sales', 'href': '/crm', 'icon': 'ShoppingCart'},
            'projects': {'label': 'Projects & Tasks', 'href': '/projects/tasks', 'icon': 'CheckSquare'},
            'designer': {'label': 'Design & GA', 'href': '/designer', 'icon': 'Palette'},
            'purchase': {'label': 'Purchase Orders', 'href': '/purchase', 'icon': 'Box'},
            'store': {'label': 'Store & Stock', 'href': '/store', 'icon': 'Building'},
            'production': {'label': 'Production Jobs', 'href': '/production', 'icon': 'Factory'},
            'hr': {'label': 'HR & Attendance', 'href': '/hr/attendance', 'icon': 'Users'},
            'accounting': {'label': 'Accounts & Billing', 'href': '/accounting', 'icon': 'Landmark'},
        }
        for mod in eff_perms.get('allowed_modules', []):
            if mod in module_route_map:
                module_shortcuts.append({
                    'module': mod,
                    **module_route_map[mod]
                })

        return Response({
            'profile': profile_data,
            'todayAttendance': today_att_data,
            'monthlySummary': monthly_summary,
            'leaveBalances': leave_balances_data,
            'pendingLeaves': pending_leaves_data,
            'tasksSummary': tasks_summary,
            'notifications': notifications_data,
            'moduleShortcuts': module_shortcuts,
            'effectivePermissions': eff_perms,
        })




import json
import logging
from datetime import datetime, date, timedelta

from . import punch_sync
from .models import PunchMachineConfig, PunchLog, BiometricEmployeeMapping
from .serializers import PunchMachineConfigSerializer, PunchLogSerializer, BiometricEmployeeMappingSerializer

logger = logging.getLogger(__name__)


def _machine_date(value):
    """Accepts yyyy-mm-dd (date inputs) and dd/mm/yyyy."""
    for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(str(value), fmt).date()
        except ValueError:
            continue
    return None


class PunchMachineConfigViewSet(viewsets.ModelViewSet):
    queryset = PunchMachineConfig.objects.all().order_by('-created_at')
    serializer_class = PunchMachineConfigSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return PunchMachineConfig.objects.none()
        if is_super_admin(user) or is_admin(user):
            return PunchMachineConfig.objects.all().order_by('-created_at')
        return PunchMachineConfig.objects.none()


class BiometricEmployeeMappingViewSet(viewsets.ModelViewSet):
    queryset = BiometricEmployeeMapping.objects.all().order_by('employee_code')
    serializer_class = BiometricEmployeeMappingSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return BiometricEmployeeMapping.objects.none()
        if is_super_admin(user) or is_admin(user):
            return BiometricEmployeeMapping.objects.all().order_by('employee_code')
        return BiometricEmployeeMapping.objects.none()

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        total_active_emps = User.objects.filter(is_active=True).count()
        mapped_emps = BiometricEmployeeMapping.objects.filter(is_active=True).values_list('employee_id', flat=True).distinct().count()
        unmapped_emps = max(0, total_active_emps - mapped_emps)
        unmapped_punches = PunchLog.objects.filter(is_mapped=False).count()

        return Response({
            'totalActiveEmployees': total_active_emps,
            'mappedEmployees': mapped_emps,
            'unmappedEmployees': unmapped_emps,
            'unmappedPunches': unmapped_punches,
        })

    @action(detail=False, methods=['post'], url_path='reprocess')
    def reprocess_unmapped(self, request):
        user = request.user
        if not (is_super_admin(user) or is_admin(user)):
            return Response({'error': 'Unauthorized'}, status=status.HTTP_403_FORBIDDEN)

        unmapped_logs = PunchLog.objects.filter(is_mapped=False)
        resolved_count = 0

        for pl in unmapped_logs:
            emp = punch_sync.resolve_employee(pl.emp_code, pl.emp_card_no)
            if emp:
                pl.erp_employee = emp
                pl.is_mapped = True
                pl.sync_error = ''
                pl.synced_to_attendance = False
                pl.save()
                resolved_count += 1

        att_processed = punch_sync.rebuild_days_from_logs()

        return Response({
            'success': True,
            'message': f"Reprocessed: {resolved_count} punches mapped to employees, {att_processed} attendance records updated.",
            'resolvedPunches': resolved_count,
            'attendanceProcessed': att_processed,
            'remainingUnmapped': PunchLog.objects.filter(is_mapped=False).count(),
        })


class PunchLogViewSet(viewsets.ModelViewSet):
    queryset = PunchLog.objects.all().order_by('-punch_datetime')
    serializer_class = PunchLogSerializer
    permission_classes = [permissions.IsAuthenticated]
    filterset_fields = ['emp_code', 'synced_to_attendance', 'is_mapped']

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return PunchLog.objects.none()
        qs = PunchLog.objects.all() if (is_super_admin(user) or is_admin(user)) else PunchLog.objects.filter(erp_employee=user)
        
        unmapped_param = self.request.query_params.get('unmapped')
        if unmapped_param == 'true':
            qs = qs.filter(is_mapped=False)
        return qs.order_by('-punch_datetime')

    @action(detail=False, methods=['get'], url_path='unmapped')
    def unmapped_logs(self, request):
        user = request.user
        if not (is_super_admin(user) or is_admin(user)):
            return Response({'error': 'Unauthorized'}, status=status.HTTP_403_FORBIDDEN)
        logs = PunchLog.objects.filter(is_mapped=False).order_by('-punch_datetime')[:100]
        return Response(PunchLogSerializer(logs, many=True).data)



_AUTO_SYNC = {'lock': None, 'last_start': 0.0, 'last_result': None, 'running': False}


def run_auto_punch_sync(min_gap_seconds=30):
    """Pull new punches from the machine in the background at most once per min_gap_seconds.
    Safe to call on every screen refresh. Returns what the caller may show: whether a pull started and the last result."""
    import threading, time as _time
    if _AUTO_SYNC['lock'] is None:
        _AUTO_SYNC['lock'] = threading.Lock()
    with _AUTO_SYNC['lock']:
        now = _time.time()
        if _AUTO_SYNC['running'] or now - _AUTO_SYNC['last_start'] < min_gap_seconds:
            return {'started': False, 'running': _AUTO_SYNC['running'], 'lastResult': _AUTO_SYNC['last_result']}
        _AUTO_SYNC['running'] = True
        _AUTO_SYNC['last_start'] = now

    def work():
        from django.db import connection
        try:
            config = punch_sync.active_config()
            if not config:
                _AUTO_SYNC['last_result'] = {'success': False, 'error': 'No active punch machine configured'}
                return
            res = punch_sync.sync(config, blocking=False)
            _AUTO_SYNC['last_result'] = {k: res.get(k) for k in ('success', 'error', 'message', 'busy', 'empty')}
        except Exception as e:
            logger.error(f'Auto punch sync failed: {e}')
            _AUTO_SYNC['last_result'] = {'success': False, 'error': str(e)}
        finally:
            _AUTO_SYNC['running'] = False
            connection.close()

    threading.Thread(target=work, daemon=True).start()
    return {'started': True, 'running': True, 'lastResult': _AUTO_SYNC['last_result']}


class PunchMachineAutoSyncView(APIView):
    """POST /api/hr/punch-machine/auto-sync/ - called by the attendance screen every 30 seconds; any logged-in user."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        return Response(run_auto_punch_sync())

    get = post

class PunchMachineSyncView(APIView):
    """
    GET  /api/hr/punch-machine/sync/  - connection status and counts
    POST /api/hr/punch-machine/sync/  - sync_mode incremental | date_range (from_date, to_date), dry_run, clean
         action = save_credentials | import_machine_employees | push (data fetched by the office computer)
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        if not (is_super_admin(user) or is_admin(user)):
            return Response({'error': 'Only admins can view sync status'}, status=status.HTTP_403_FORBIDDEN)

        total_active = User.objects.filter(is_active=True).count()
        mapped = BiometricEmployeeMapping.objects.filter(is_active=True).values_list('employee_id', flat=True).distinct().count()
        machine = punch_sync.active_config()
        if machine and machine.machine_codes:
            total_active = len(machine.machine_codes)
            mapped = BiometricEmployeeMapping.objects.filter(
                is_active=True, machine_emp_code__in=machine.machine_codes).count()
        data = {
            'configured': False,
            'total_logs': PunchLog.objects.count(),
            'pending_sync': PunchLog.objects.filter(synced_to_attendance=False).count(),
            'synced': PunchLog.objects.filter(synced_to_attendance=True).count(),
            'mapped_logs': PunchLog.objects.filter(is_mapped=True).count(),
            'unmapped_logs': PunchLog.objects.filter(is_mapped=False).count(),
            'total_active_employees': total_active,
            'mapped_employees': mapped,
            'unmapped_employees': max(0, total_active - mapped),
        }
        config = punch_sync.active_config()
        if not config:
            data['message'] = 'No active punch machine configuration found.'
            return Response(data)
        last = _AUTO_SYNC['last_result'] or {}
        stats = punch_sync.read_sync_state(config)
        # Prefer the DB-shared sync state so every Gunicorn worker reports the same status.
        if stats:
            last_error = '' if stats.get('ok', True) else str(stats.get('err') or '')
        else:
            last_error = '' if last.get('success', True) else last.get('error', '')
        data.update({
            'configured': True,
            'machine_name': config.machine_name,
            'base_url': config.base_url,
            'corporate_id': config.corporate_id,
            'username': config.username,
            'is_active': config.is_active,
            'last_sync_time': config.last_sync_time,
            'last_error': last_error,
            'last_sync_stats': stats,
            'sync_running': bool(_AUTO_SYNC.get('running')),
        })
        return Response(data)

    def post(self, request):
        user = request.user
        if not (is_super_admin(user) or is_admin(user)):
            return Response({'error': 'Only admins can trigger sync'}, status=status.HTTP_403_FORBIDDEN)

        action_name = request.data.get('action')
        if action_name == 'save_credentials':
            return self._save_credentials(request)

        config = punch_sync.active_config()
        if not config:
            return Response({'success': False, 'error': 'No active punch machine configuration found. Save the machine credentials first.'},
                            status=status.HTTP_400_BAD_REQUEST)

        dry_run = bool(request.data.get('dry_run', False))
        clean = bool(request.data.get('clean', False))
        mode = request.data.get('sync_mode', 'incremental')
        try:
            if action_name == 'push':
                return self._push(request, config)
            if action_name == 'import_machine_employees':
                today = timezone.localdate()
                result = punch_sync.sync(config, today - timedelta(days=45), today, mode='import')
                result['total_imported'] = result.get('employees_created', 0)
                return Response(result)
            if mode == 'incremental':
                return Response(punch_sync.sync(config, dry_run=dry_run))
            start, end = _machine_date(request.data.get('from_date')), _machine_date(request.data.get('to_date'))
            if not start or not end or start > end or (end - start).days > 366:
                return Response({'success': False, 'error': 'Give a From and To date (From before To, at most one year).'},
                                status=status.HTTP_400_BAD_REQUEST)
            return Response(punch_sync.sync(config, start, end, dry_run=dry_run, clean=clean, mode='date_range'))
        except Exception as e:
            logger.exception('Punch machine sync error')
            return Response({'success': False, 'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _push(self, request, config):
        """Machine data fetched elsewhere. Sent as one JSON string so eTimeOffice field names arrive untouched."""
        try:
            payload = json.loads(request.data.get('payload') or '')
            start, end = _machine_date(payload['from_date']), _machine_date(payload['to_date'])
            inout, punches = list(payload['inout']), list(payload['punches'])
        except (ValueError, KeyError, TypeError):
            start = end = None
        if not start or not end or start > end:
            return Response({'success': False, 'error': 'Invalid payload'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(punch_sync.apply(config, start, end, inout, punches, clean=bool(request.data.get('clean')), mode='push'))

    def _save_credentials(self, request):
        config = punch_sync.active_config() or PunchMachineConfig()
        fields = {
            'corporate_id': request.data.get('corporate_id'),
            'username': request.data.get('username'),
            'password': request.data.get('password'),
            'base_url': request.data.get('base_url'),
        }
        changed = False
        for name, value in fields.items():
            if value and value != getattr(config, name):
                setattr(config, name, value)
                changed = True
        if changed:
            config.last_sync_time = None  # a different account: the next sync reloads from last month
        config.is_active = True
        config.save()
        PunchMachineConfig.objects.exclude(pk=config.pk).update(is_active=False)
        _AUTO_SYNC['last_result'] = None
        return Response({
            'success': True,
            'message': 'Machine credentials saved.',
            'corporate_id': config.corporate_id,
            'username': config.username,
            'base_url': config.base_url,
        })
