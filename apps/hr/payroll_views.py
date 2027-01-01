from apps.core.softdelete import SoftDeleteViewSetMixin
import calendar
import csv
import io
from datetime import date
from decimal import Decimal

from django.db.models import Count, Sum
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.authentication.models import User
from apps.core.rbac_permissions import is_admin, is_super_admin

from . import payroll_engine as eng
from .models import (
    AttendanceRegularization, EmployeeAdvanceLoan, LeaveRequest, OvertimeRecord, PayrollRecord, PayrollSettings, SalaryStructure,
)
from .payslip_pdf import build_payslip, build_zip, safe_name
from .serializers import PayrollRecordSerializer, SalaryStructureSerializer


def _admin(user):
    return bool(user and user.is_authenticated and (is_super_admin(user) or is_admin(user)))


def _company():
    try:
        from apps.core.models import CompanySetting
        c = CompanySetting.objects.first()
    except Exception:
        c = None
    if not c:
        return {'name': 'UMA TECHNO FAB', 'address': '', 'contact': '', 'phone': '', 'website': '', 'email': ''}
    addr = ', '.join(x for x in [c.address, c.city, c.state, c.pincode] if x)
    contact = ' | '.join(x for x in [f'Ph: {c.phone}' if c.phone else '', c.email, f'GSTIN: {c.gstin}' if c.gstin else '', f'PAN: {c.pan}' if c.pan else ''] if x)
    return {'name': c.company_name, 'address': addr, 'contact': contact, 'phone': c.phone or '', 'website': c.website or '', 'email': c.email or ''}


def _period_or_400(request):
    p = request.query_params.get('period') or request.data.get('period') or request.data.get('monthYear') or request.data.get('month_year')
    try:
        y, m = eng.parse_period(p)
    except ValueError as e:
        return None, Response({'error': str(e)}, status=400)
    return f'{y}-{m:02d}', None


class SalaryStructureViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = SalaryStructure.objects.all().order_by('employee_id', '-effective_from')
    serializer_class = SalaryStructureSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['structure_name', 'employee_name', 'employee_id']
    filterset_fields = ['status', 'employee_id']

    def get_queryset(self):
        qs = super().get_queryset()
        if not _admin(self.request.user):
            qs = qs.filter(employee_id=self.request.user.id)
        p = self.request.query_params
        if p.get('status'):
            qs = qs.filter(status__iexact=p['status'])
        if p.get('employee_id') or p.get('employeeId'):
            qs = qs.filter(employee_id=p.get('employee_id') or p.get('employeeId'))
        return qs

    def _guard(self, request):
        if not _admin(request.user):
            return Response({'error': 'Only administrators can manage salary structures.'}, status=403)
        return None

    @staticmethod
    def _fill_name(row):
        """employee_name is optional in requests — take it from the employee master."""
        if not row.get('employee_name') and row.get('employee_id'):
            u = User.objects.filter(id=row['employee_id']).first()
            if u:
                row['employee_name'] = f'{u.first_name} {u.last_name}'.strip() or u.username
        return row

    @staticmethod
    def _apply_figures(inst):
        for k, v in eng.structure_figures(inst).items():
            setattr(inst, k, v)

    def create(self, request, *args, **kwargs):
        denied = self._guard(request)
        if denied:
            return denied
        payload = dict(request.data)
        payload.setdefault('id', 'auto')   # primary key is generated below
        self._fill_name(payload)
        ser = self.get_serializer(data=payload)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        d.pop('id', None)
        existing = SalaryStructure.objects.filter(employee_id=d['employee_id'], status='Active').order_by('-effective_from').first()
        # same effective date -> edit in place; later date -> new revision and retire the old one
        if existing and existing.effective_from == d['effective_from']:
            for k, v in d.items():
                setattr(existing, k, v)
            inst = existing
        else:
            if existing:
                SalaryStructure.objects.filter(employee_id=d['employee_id'], status='Active').update(status='Inactive')
            inst = SalaryStructure(id=f"SAL-{d['employee_id']}-{d['effective_from']:%Y%m%d}", **d)
            if SalaryStructure.all_objects.filter(pk=inst.id).exists():
                inst.id = f"{inst.id}-{timezone.now():%H%M%S}"
        if not inst.employee_name:
            u = User.objects.filter(id=inst.employee_id).first()
            inst.employee_name = (f'{u.first_name} {u.last_name}'.strip() or u.username) if u else inst.employee_id
        self._apply_figures(inst)
        inst.save()
        return Response(self.get_serializer(inst).data, status=201)

    def update(self, request, *args, **kwargs):
        denied = self._guard(request)
        if denied:
            return denied
        partial = kwargs.pop('partial', False)
        inst = self.get_object()
        ser = self.get_serializer(inst, data=request.data, partial=partial)
        ser.is_valid(raise_exception=True)
        inst = ser.save()
        self._apply_figures(inst)
        inst.save()
        return Response(self.get_serializer(inst).data)

    def destroy(self, request, *args, **kwargs):
        return self._guard(request) or super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=['post'], url_path='bulk-save')
    def bulk_save(self, request):
        """Save many structures at once (the salary grid / CSV import). Body: {rows:[{employeeId, basicSalary, ...}]}"""
        denied = self._guard(request)
        if denied:
            return denied
        saved, errors = 0, []
        for i, row in enumerate(request.data.get('rows') or []):
            row = dict(row)
            row.setdefault('id', 'auto')
            self._fill_name(row)
            row.setdefault('structure_name', 'Monthly Salary')
            row.setdefault('effective_from', str(date.today().replace(day=1)))
            row.setdefault('status', 'Active')
            ser = self.get_serializer(data=row)
            if not ser.is_valid():
                errors.append({'row': i + 1, 'employeeId': row.get('employee_id'), 'error': '; '.join(f'{k}: {" ".join(map(str, v))}' for k, v in ser.errors.items())})
                continue
            d = dict(ser.validated_data)
            d.pop('id', None)
            inst = SalaryStructure.objects.filter(employee_id=d['employee_id'], status='Active').order_by('-effective_from').first()
            if inst:
                for k, v in d.items():
                    setattr(inst, k, v)
                inst.status = 'Active'
            else:
                inst = SalaryStructure(id=f"SAL-{d['employee_id']}-{d['effective_from']:%Y%m%d}", **d)
            if not inst.employee_name:
                u = User.objects.filter(id=inst.employee_id).first()
                inst.employee_name = (f'{u.first_name} {u.last_name}'.strip() or u.username) if u else inst.employee_id
            self._apply_figures(inst)
            inst.save()
            saved += 1
        return Response({'saved': saved, 'errors': errors})

    @action(detail=False, methods=['get'], url_path='employees')
    def employees(self, request):
        """Every active employee with their current structure (null if none) — drives the salary grid."""
        denied = self._guard(request)
        if denied:
            return denied
        structs = eng.active_structures(date(2100, 1, 1))
        out = []
        for u in eng.eligible_users():
            s = structs.get(u.id)
            out.append({
                'employeeId': u.id, 'employeeName': f'{u.first_name} {u.last_name}'.strip() or u.username, 'department': u.department_name,
                'designation': u.designation, 'joiningDate': u.joining_date, 'bankAccountNo': u.bank_account_no, 'bankIfsc': u.bank_ifsc,
                'structure': SalaryStructureSerializer(s).data if s else None,
            })
        return Response(out)


class PayrollRecordViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = PayrollRecord.objects.all().order_by('-period_ym', 'employee_name')
    serializer_class = PayrollRecordSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['payroll_number', 'employee_name', 'department', 'month_year']
    filterset_fields = ['status', 'month_year', 'period_ym', 'financial_year', 'employee_id', 'payment_status']

    def _period_qs(self, period):
        from django.db.models import Q
        y, m = eng.parse_period(period)
        lbl = eng.period_label(y, m)
        return PayrollRecord.objects.filter(Q(period_ym=period) | (Q(period_ym='') & Q(month_year__iexact=lbl)))

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return PayrollRecord.objects.none()
        from django.db.models import Q
        qs = PayrollRecord.objects.all().order_by('-period_ym', 'employee_name')
        if not _admin(user):
            qs = qs.filter(employee_id=user.id).exclude(status='Draft')  # everyone else: own slips, never drafts
        p = self.request.query_params
        period = p.get('period_ym') or p.get('period')
        if period:
            try:
                y, m = eng.parse_period(period)
                ym = f'{y}-{m:02d}'
                lbl = eng.period_label(y, m)
                qs = qs.filter(Q(period_ym=ym) | (Q(period_ym='') & Q(month_year__iexact=lbl)))
            except ValueError:
                qs = qs.filter(period_ym=period)
        if p.get('month_year'):
            qs = qs.filter(month_year__iexact=p['month_year'])
        if p.get('status'):
            qs = qs.filter(status__iexact=p['status'])
        if p.get('employee_id') or p.get('employeeId'):
            qs = qs.filter(employee_id=p.get('employee_id') or p.get('employeeId'))
        if p.get('financial_year'):
            qs = qs.filter(financial_year=p['financial_year'])
        if p.get('payment_status'):
            qs = qs.filter(payment_status__iexact=p['payment_status'])
        if p.get('department'):
            qs = qs.filter(department__iexact=p['department'])
        return qs

    def _guard(self, request):
        if not _admin(request.user):
            return Response({'error': 'Only administrators can manage payroll.'}, status=403)
        return None

    def create(self, request, *args, **kwargs):
        return self._guard(request) or Response({'error': 'Payroll records are created by "Calculate payroll", not by hand.'}, status=405)

    def update(self, request, *args, **kwargs):
        return self._guard(request) or Response({'error': 'Use the Adjust action to change a payroll record.'}, status=405)

    partial_update = update

    def destroy(self, request, *args, **kwargs):
        denied = self._guard(request)
        if denied:
            return denied
        rec = self.get_object()
        if rec.status != 'Draft':
            return Response({'error': f'A {rec.status} payroll cannot be deleted. Reopen it first.'}, status=400)
        return super().destroy(request, *args, **kwargs)

    # ------------------------------------------------------------- calculation
    def _calculate(self, request):
        denied = self._guard(request)
        if denied:
            return denied
        period = request.data.get('period') or request.data.get('monthYear') or request.data.get('month_year')
        ids = request.data.get('employeeIds') or request.data.get('employee_ids') or None
        dry = bool(request.data.get('dryRun') or request.data.get('dry_run'))
        actor = getattr(request.user, 'username', '') or ''
        try:
            res = eng.calculate_month(period, ids, dry_run=dry, actor=actor)
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        if not dry:
            res['records'] = PayrollRecordSerializer(res['records'], many=True).data
        res['dryRun'] = dry
        return Response(res, status=200 if dry else 201)

    @action(detail=False, methods=['post'], url_path='calculate')
    def calculate(self, request):
        return self._calculate(request)

    @action(detail=False, methods=['post'], url_path='generate-monthly-payroll')
    def generate_monthly_payroll(self, request):  # kept for old clients; now runs the real engine
        return self._calculate(request)

    @action(detail=True, methods=['post'], url_path='adjust')
    def adjust(self, request, pk=None):
        denied = self._guard(request)
        if denied:
            return denied
        rec = self.get_object()
        if rec.status != 'Draft':
            return Response({'error': f'Only Draft payroll can be adjusted (this is {rec.status}). Reopen it first.'}, status=400)
        g = lambda *k: next((request.data[x] for x in k if x in request.data), None)
        try:
            oe, od, tds = g('otherEarnings', 'other_earnings'), g('otherDeductions', 'other_deductions'), g('tdsDeduction', 'tds_deduction')
            loan_ov = g('loanAdvanceRecovery', 'loan_advance_recovery')
            defer_loan = bool(g('deferLoan', 'defer_loan'))
            if oe is not None:
                rec.other_earnings = max(Decimal('0'), eng.r2(oe))
            if od is not None:
                rec.other_deductions = max(Decimal('0'), eng.r2(od))
            if tds is not None:
                rec.tds_deduction = max(Decimal('0'), eng.r2(tds))
            if defer_loan:
                rec.loan_advance_recovery = Decimal('0')
                rec.advance_recovery = Decimal('0')
                rec.due_loan_recovery = Decimal('0')
                rec.rasan_recovery = Decimal('0')
                rec.loan_recovery_detail = []
            elif loan_ov is not None:
                new_loan = max(Decimal('0'), eng.r2(loan_ov))
                old_loan = eng.D(rec.loan_advance_recovery)
                rec.loan_advance_recovery = new_loan
                if new_loan == 0:
                    rec.advance_recovery = Decimal('0')
                    rec.due_loan_recovery = Decimal('0')
                    rec.rasan_recovery = Decimal('0')
                    rec.loan_recovery_detail = []
                elif old_loan > 0 and rec.loan_recovery_detail:
                    ratio = new_loan / old_loan
                    scaled = []
                    for item in rec.loan_recovery_detail:
                        scaled.append({**item, 'amount': float(eng.r2(eng.D(item.get('amount')) * ratio))})
                    rec.loan_recovery_detail = scaled
                    rec.due_loan_recovery = new_loan
        except Exception:
            return Response({'error': 'Amounts must be numbers.'}, status=400)
        if g('remarks') is not None:
            rec.remarks = str(g('remarks'))[:1000]
        eng.recompute_totals(rec)
        rec.save()
        return Response(PayrollRecordSerializer(rec).data)

    # ------------------------------------------------------------- workflow
    def _approve_perm_check(self, request, rec):
        from apps.core.approval_routes import find_user, refusal
        return refusal(request.user, find_user(rec.employee_id), _admin(request.user),
                       'Only an authorized approver can approve this payroll.')

    @action(detail=True, methods=['post'], url_path='approve')
    def approve_payroll(self, request, pk=None):
        rec = self.get_object()
        denied = self._approve_perm_check(request, rec)
        if denied:
            return denied
        try:
            eng.approve_record(rec, getattr(request.user, 'username', '') or 'HR', user_obj=request.user)
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        rec.refresh_from_db()
        return Response(PayrollRecordSerializer(rec).data)

    @action(detail=False, methods=['post'], url_path='approve-month')
    def approve_month(self, request):
        period, err = _period_or_400(request)
        if err:
            return err
        ok, failed = 0, []
        for rec in self._period_qs(period).filter(status='Draft'):
            denied = self._approve_perm_check(request, rec)
            if denied:
                failed.append({'employeeId': rec.employee_id, 'employeeName': rec.employee_name, 'error': denied.data.get('error', 'Not permitted')})
                continue
            try:
                eng.approve_record(rec, getattr(request.user, 'username', '') or 'HR', user_obj=request.user)
                ok += 1
            except ValueError as e:
                failed.append({'employeeId': rec.employee_id, 'employeeName': rec.employee_name, 'error': str(e)})
        return Response({'approved': ok, 'failed': failed})

    @action(detail=True, methods=['post'], url_path='reopen')
    def reopen(self, request, pk=None):
        denied = self._guard(request)
        if denied:
            return denied
        rec = self.get_object()
        try:
            eng.reopen_record(rec)
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        rec.refresh_from_db()
        return Response(PayrollRecordSerializer(rec).data)

    def _pay(self, rec, data):
        paid_on = data.get('paidDate') or data.get('paid_date')
        d = eng.parse_date_flex(paid_on) if paid_on else timezone.localdate()
        eng.mark_paid(rec, d or timezone.localdate(), data.get('paymentMode') or data.get('payment_mode') or 'Bank Transfer',
                      data.get('paymentRef') or data.get('payment_ref') or '', data.get('bankLedger') or data.get('bank_ledger') or '')

    @action(detail=True, methods=['post'], url_path='mark-paid')
    def mark_paid(self, request, pk=None):
        denied = self._guard(request)
        if denied:
            return denied
        rec = self.get_object()
        try:
            self._pay(rec, request.data)
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        rec.refresh_from_db()
        return Response(PayrollRecordSerializer(rec).data)

    @action(detail=False, methods=['post'], url_path='mark-paid-month')
    def mark_paid_month(self, request):
        denied = self._guard(request)
        if denied:
            return denied
        period, err = _period_or_400(request)
        if err:
            return err
        ids = request.data.get('ids')
        qs = PayrollRecord.objects.filter(period_ym=period, status='Approved')
        if ids:
            qs = qs.filter(id__in=ids)
        n = 0
        for rec in qs:
            try:
                self._pay(rec, request.data)
                n += 1
            except ValueError:
                pass
        return Response({'paid': n})

    # ------------------------------------------------------------- insight
    @action(detail=False, methods=['get'], url_path='readiness')
    def readiness(self, request):
        denied = self._guard(request)
        if denied:
            return denied
        period, err = _period_or_400(request)
        if err:
            return err
        y, m = eng.parse_period(period)
        first, last = date(y, m, 1), date(y, m, __import__('calendar').monthrange(y, m)[1])
        users = list(eng.eligible_users())
        structs = eng.active_structures(last)
        missing = [{'employeeId': u.id, 'employeeName': f'{u.first_name} {u.last_name}'.strip() or u.username, 'department': u.department_name}
                   for u in users if u.id not in structs]
        no_bank = [u.id for u in users if u.id in structs and not u.bank_account_no]
        att_days = date.today() >= first
        return Response({
            'period': period, 'label': eng.period_label(y, m), 'activeEmployees': len(users), 'withStructure': len(users) - len(missing),
            'missingStructure': missing, 'missingBankCount': len(no_bank), 'monthComplete': date.today() > last, 'monthStarted': att_days,
            'pendingLeaves': LeaveRequest.objects.filter(status='Pending', from_date__lte=last, to_date__gte=first).count(),
            'pendingRegularizations': AttendanceRegularization.objects.filter(status='Pending', date__gte=first, date__lte=last).count(),
            'pendingOvertime': OvertimeRecord.objects.filter(status='Pending', date__gte=first, date__lte=last).count(),
            'statusCounts': dict(PayrollRecord.objects.filter(period_ym=period).values_list('status').annotate(c=Count('id'))),
        })

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        denied = self._guard(request)
        if denied:
            return denied
        period, err = _period_or_400(request)
        if err:
            return err
        qs = self._period_qs(period)
        tot = qs.aggregate(gross=Sum('gross_earnings'), ded=Sum('total_deductions'), net=Sum('net_salary'), reimb=Sum('reimbursement_amount'),
                           epf=Sum('employer_pf'), eesi=Sum('employer_esi'), pf=Sum('pf_deduction'), esi=Sum('esi_deduction'), pt=Sum('pt_deduction'),
                           tds=Sum('tds_deduction'), loan=Sum('loan_advance_recovery'), ot=Sum('overtime_amount'), ctc=Sum('total_ctc'))
        dept = list(qs.values('department').annotate(headcount=Count('id'), net=Sum('net_salary'), gross=Sum('gross_earnings')).order_by('-net'))
        f = lambda v: float(v or 0)
        return Response({
            'period': period, 'headcount': qs.count(), **{k: f(v) for k, v in tot.items()},
            'byStatus': {s: {'count': c, 'net': f(n)} for s, c, n in qs.values_list('status').annotate(c=Count('id'), n=Sum('net_salary'))},
            'byDepartment': [{'department': d['department'] or 'General', 'headcount': d['headcount'], 'net': f(d['net']), 'gross': f(d['gross'])} for d in dept],
        })

    @action(detail=False, methods=['get'], url_path='available-periods')
    def available_periods(self, request):
        denied = self._guard(request)
        if denied:
            return denied
        rows = (PayrollRecord.objects.exclude(period_ym='').values('period_ym')
                .annotate(count=Count('id')).order_by('-period_ym'))
        out = []
        for r in rows:
            try:
                y, m = eng.parse_period(r['period_ym'])
                lbl = eng.period_label(y, m)
            except ValueError:
                lbl = r['period_ym']
            out.append({'period': r['period_ym'], 'label': lbl, 'count': r['count']})
        return Response(out)

    @action(detail=False, methods=['get'], url_path='trend')
    def trend(self, request):
        denied = self._guard(request)
        if denied:
            return denied
        rows = (PayrollRecord.objects.exclude(period_ym='').values('period_ym')
                .annotate(gross=Sum('gross_earnings'), net=Sum('net_salary'), ctc=Sum('total_ctc'), headcount=Count('id')).order_by('-period_ym')[:6])
        return Response([{'period': r['period_ym'], 'gross': float(r['gross'] or 0), 'net': float(r['net'] or 0), 'ctc': float(r['ctc'] or 0), 'headcount': r['headcount']}
                         for r in reversed(list(rows))])

    @action(detail=False, methods=['get', 'post'], url_path='settings')
    def payroll_settings(self, request):
        s = PayrollSettings.load()
        fields = ['days_basis', 'pf_rate', 'pf_wage_ceiling', 'esi_employee_rate', 'esi_employer_rate', 'esi_gross_ceiling', 'pt_slabs', 'ot_multiplier',
                  'shift_hours', 'unpaid_leave_keywords']
        if request.method == 'POST':
            denied = self._guard(request)
            if denied:
                return denied
            d = request.data
            if str(d.get('days_basis', d.get('daysBasis', s.days_basis))) not in ('calendar', 'fixed26', 'fixed30'):
                return Response({'error': 'days_basis must be calendar, fixed26 or fixed30.'}, status=400)
            for f in fields:
                camel = ''.join(w.capitalize() if i else w for i, w in enumerate(f.split('_')))
                if f in d or camel in d:
                    setattr(s, f, d.get(f, d.get(camel)))
            slabs = s.pt_slabs
            if not isinstance(slabs, list) or not slabs or slabs[-1].get('upto') is not None:
                return Response({'error': 'Professional tax slabs must be a list whose last slab has no upper limit.'}, status=400)
            s.save()
        return Response({f: getattr(s, f) for f in fields})

    # ------------------------------------------------------------- salary register (the company's monthly salary sheet)
    @action(detail=False, methods=['get'], url_path='register')
    def register(self, request):
        """
        The monthly salary sheet as the company keeps it: No, Name, Salary, Present Day, Working Hours, Net Salary,
        Advance, Rasan, Salary, Total Loan, Due Loan, Pending Loan, Net Salary, Payable Salary, Remarks.
        Grouped by the employee's work location (unit); ?location=<unit> filters one unit.
        """
        denied = self._guard(request)
        if denied:
            return denied
        period, err = _period_or_400(request)
        if err:
            return err
        y, m = (int(x) for x in period.split('-'))
        last_day = date(y, m, calendar.monthrange(y, m)[1])
        want = (request.query_params.get('location') or '').strip().lower()

        recs = list(self._period_qs(period).order_by('employee_name', 'employee_id'))
        ids = [r.employee_id for r in recs]
        users = {u.id: u for u in User.objects.filter(id__in=ids)}
        structs = eng.active_structures(last_day)
        loans = {}
        for ln in EmployeeAdvanceLoan.objects.filter(employee_id__in=ids, status='Active'):
            if eng.loan_kind(ln.loan_type) == 'loan':
                loans.setdefault(ln.employee_id, []).append(ln)

        def f(v):
            return float(Decimal(str(v or 0)))

        rows, locations = [], {}
        for r in recs:
            u = users.get(r.employee_id)
            loc = ((getattr(u, 'work_location', '') or '').strip()) or 'Unit'
            locations[loc] = locations.get(loc, 0) + 1
            if want and loc.lower() != want:
                continue
            st = structs.get(r.employee_id)
            monthly = (f(st.basic_salary) + f(st.hra) + f(st.conveyance_allowance) + f(st.medical_allowance) + f(st.special_allowance)
                       + f(st.washing_allowance) + f(st.bonus)) if st else f(r.basic_salary) + f(r.hra) + f(r.allowances)
            adv, ras, due = f(r.advance_recovery), f(r.rasan_recovery), f(r.due_loan_recovery)
            # records made before the split only know the combined figure: show it under Due Loan
            rest = f(r.loan_advance_recovery) - (adv + ras + due)
            if rest > 0:
                due += rest
            my_loans = loans.get(r.employee_id, [])
            total_loan = sum(f(l.sanctioned_amount) for l in my_loans)
            pending = max(0.0, sum(f(l.outstanding_balance) for l in my_loans) - due)
            earned = f(r.gross_earnings)
            net = f(r.net_salary)
            rows.append({
                'recordId': r.id, 'employeeId': r.employee_id, 'name': r.employee_name, 'department': r.department,
                'designation': r.designation, 'location': loc, 'status': r.status,
                'salary': round(monthly, 2), 'presentDay': f(r.present_days), 'paidDays': f(r.paid_days),
                'workingHours': f(r.work_hours), 'netSalary1': round(earned, 2), 'advance': adv, 'rasan': ras,
                'salary2': round(earned - adv - ras, 2), 'totalLoan': round(total_loan, 2), 'dueLoan': due,
                'pendingLoan': round(pending, 2), 'netSalary2': round(net, 2), 'payableSalary': float(round(net)),
                'remarks': r.remarks or ('; '.join(r.calc_notes or [])[:160]),
            })
        for i, row in enumerate(rows, 1):
            row['no'] = i
        keys = ['salary', 'presentDay', 'paidDays', 'workingHours', 'netSalary1', 'advance', 'rasan', 'salary2', 'totalLoan', 'dueLoan',
                'pendingLoan', 'netSalary2', 'payableSalary']
        totals = {k: round(sum(r[k] for r in rows), 2) for k in keys}
        company = _company()
        return Response({
            'period': period, 'label': eng.period_label(y, m), 'company': company.get('name', ''), 'rows': rows, 'totals': totals,
            'locations': [{'name': k, 'count': v} for k, v in sorted(locations.items())],
        })

    # ------------------------------------------------------------- documents
    @action(detail=True, methods=['get'], url_path='payslip-pdf')
    def payslip_pdf(self, request, pk=None):
        rec = self.get_object()
        resp = HttpResponse(build_payslip(rec, _company()), content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="{safe_name(rec)}"'
        return resp

    @action(detail=False, methods=['get'], url_path='payslips-zip')
    def payslips_zip(self, request):
        denied = self._guard(request)
        if denied:
            return denied
        period, err = _period_or_400(request)
        if err:
            return err
        recs = list(PayrollRecord.objects.filter(period_ym=period, status__in=['Approved', 'Paid']).order_by('employee_name'))
        if not recs:
            return Response({'error': 'No approved payslips for this month.'}, status=404)
        resp = HttpResponse(build_zip(recs, _company()), content_type='application/zip')
        resp['Content-Disposition'] = f'attachment; filename="payslips-{period}.zip"'
        return resp

    @action(detail=False, methods=['get'], url_path='bank-sheet')
    def bank_sheet(self, request):
        denied = self._guard(request)
        if denied:
            return denied
        period, err = _period_or_400(request)
        if err:
            return err
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['Employee ID', 'Name', 'Bank', 'Account No', 'IFSC', 'Net Salary', 'Status', 'Payroll Ref'])
        for r in PayrollRecord.objects.filter(period_ym=period, status__in=['Approved', 'Paid']).order_by('employee_name'):
            w.writerow([r.employee_id, r.employee_name, r.bank_name, r.bank_account_no, r.bank_ifsc, r.net_salary, r.status, r.payroll_number])
        resp = HttpResponse('﻿' + buf.getvalue(), content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="bank-transfer-{period}.csv"'
        return resp
