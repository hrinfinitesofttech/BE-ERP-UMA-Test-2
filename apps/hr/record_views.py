"""Shift roster and full & final settlement: simple records that must be shared by every computer."""
from datetime import date, datetime
from decimal import Decimal
import io

from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.authentication.models import User

from . import payroll_engine as eng
from .models import (
    EmployeeAdvanceLoan, EmployeeExit, FullFinalSettlement, LeaveBalance,
    ReimbursementExpense, SalaryStructure, ShiftRoster,
)
from .views import _is_hr_privileged


class _RecordSerializer(serializers.BaseSerializer):
    def to_representation(self, obj):
        return {**obj.data, 'id': obj.id, 'employee_id': obj.employee_id}

    def to_internal_value(self, data):
        values = dict(data)
        record_id = str(values.pop('id', '') or '').strip()
        employee_id = str(values.pop('employee_id', '') or '').strip()
        if self.instance is None:
            if not record_id or not employee_id:
                raise serializers.ValidationError({'detail': 'id and employeeId are required.'})
            if self.Meta.model.objects.filter(id=record_id).exists():
                raise serializers.ValidationError({'id': 'This record already exists.'})
            return {'id': record_id, 'employee_id': employee_id, 'data': values}
        return {'employee_id': employee_id or self.instance.employee_id, 'data': {**self.instance.data, **values}}

    def create(self, validated_data):
        return self.Meta.model.objects.create(**validated_data)

    def update(self, instance, validated_data):
        for name, value in validated_data.items():
            setattr(instance, name, value)
        instance.save()
        return instance


class ShiftRosterSerializer(_RecordSerializer):
    class Meta:
        model = ShiftRoster


class FullFinalSettlementSerializer(_RecordSerializer):
    class Meta:
        model = FullFinalSettlement


class _HRWrite(permissions.IsAuthenticated):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        return request.method in permissions.SAFE_METHODS or _is_hr_privileged(request.user)


def _num(v):
    try:
        return Decimal(str(v if v not in (None, '') else 0))
    except Exception:
        return Decimal('0')


def _fnf_pdf_bytes(obj, company):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from .pdf_common import BLUE, footer_drawer, logo

    d = obj.data or {}
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=12 * mm, bottomMargin=20 * mm)
    styles = getSampleStyleSheet()
    title_s = ParagraphStyle('ft', parent=styles['Heading2'], textColor=BLUE, fontSize=14, spaceAfter=2)
    sub_s = ParagraphStyle('fs', parent=styles['Normal'], textColor=colors.HexColor('#475569'), fontSize=8.5)
    head_cells = []
    lg = logo(30)
    head_cells.append(lg if lg else Paragraph(f"<b>{company.get('name', 'UMA TECHNO FAB')}</b>", title_s))
    head_cells.append(Paragraph(
        f"<b>{company.get('name', 'UMA TECHNO FAB')}</b><br/>"
        f"<font size=8 color='#475569'>{company.get('address', '')}</font><br/>"
        f"<font size=8 color='#475569'>{company.get('contact', '')}</font>",
        ParagraphStyle('hdr', parent=styles['Normal'], fontSize=10, leading=13, alignment=2)
    ))
    story = [Table([head_cells], colWidths=[45 * mm, 137 * mm])]
    story.append(Spacer(1, 5 * mm))
    story.append(Paragraph('FULL &amp; FINAL SETTLEMENT STATEMENT', ParagraphStyle('st', parent=styles['Heading1'], fontSize=13, textColor=BLUE, alignment=1)))
    story.append(Paragraph(f"Settlement Ref: <b>{obj.id}</b> &nbsp;|&nbsp; Status: <b>{d.get('payment_status', 'Pending')}</b>", ParagraphStyle('ref', parent=sub_s, alignment=1)))
    story.append(Spacer(1, 5 * mm))

    info = [
        ['Employee Name', str(d.get('employee_name', '')), 'Employee ID', obj.employee_id],
        ['Exit Reference', str(d.get('exit_id', '—')), 'Last Working Date', str(d.get('last_working_date', '—'))],
        ['Settlement Date', str(d.get('settlement_date', '—')), 'Accounting JV Ref', str(d.get('accounting_voucher_ref', '—'))],
    ]
    it = Table(info, colWidths=[36 * mm, 55 * mm, 36 * mm, 55 * mm])
    it.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F1F5F9')),
        ('BACKGROUND', (2, 0), (2, -1), colors.HexColor('#F1F5F9')),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('PADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(it)
    story.append(Spacer(1, 6 * mm))

    def fmt(val):
        return f"Rs. {float(_num(val)):,.2f}"

    pend_amt = _num(d.get('pending_salary_amount'))
    leave_amt = _num(d.get('leave_encashment_amount'))
    bonus = _num(d.get('bonus_incentive'))
    ot = _num(d.get('overtime_amount'))
    reimb = _num(d.get('reimbursements_amount'))
    tot_add = pend_amt + leave_amt + bonus + ot + reimb

    adv = _num(d.get('advance_recovery'))
    loan = _num(d.get('loan_recovery'))
    notice = _num(d.get('notice_period_recovery'))
    other = _num(d.get('other_deductions'))
    tot_ded = adv + loan + notice + other
    net = _num(d.get('net_final_payable') if d.get('net_final_payable') not in (None, '') else (tot_add - tot_ded))

    rows = [
        ['EARNINGS & ADDITIONS', 'AMOUNT', 'RECOVERIES & DEDUCTIONS', 'AMOUNT'],
        [f"Pending Salary ({d.get('pending_salary_days', 0)} days)", fmt(pend_amt), 'Advance Recovery', fmt(adv)],
        [f"Leave Encashment ({d.get('leave_encashment_days', 0)} days)", fmt(leave_amt), 'Loan Recovery', fmt(loan)],
        ['Bonus / Incentive', fmt(bonus), 'Notice Period Shortfall', fmt(notice)],
        ['Overtime Dues', fmt(ot), 'Other Deductions', fmt(other)],
        ['Reimbursements', fmt(reimb), '', ''],
        ['TOTAL ADDITIONS', fmt(tot_add), 'TOTAL DEDUCTIONS', fmt(tot_ded)],
    ]
    bt = Table(rows, colWidths=[60 * mm, 31 * mm, 60 * mm, 31 * mm])
    bt.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), BLUE),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#F1F5F9')),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
        ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
        ('ALIGN', (3, 1), (3, -1), 'RIGHT'),
        ('FONTSIZE', (0, 0), (-1, -1), 8.5),
        ('PADDING', (0, 0), (-1, -1), 5),
    ]))
    story.append(bt)
    story.append(Spacer(1, 5 * mm))
    nt = Table([[f'NET FINAL PAYABLE: {fmt(net)}']], colWidths=[182 * mm])
    nt.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#ECFDF5')),
        ('BOX', (0, 0), (-1, -1), 1.0, colors.HexColor('#10B981')),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.HexColor('#065F46')),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 12),
        ('ALIGN', (0, 0), (-1, -1), 'RIGHT'),
        ('PADDING', (0, 0), (-1, -1), 8),
    ]))
    story.append(nt)
    if d.get('remarks'):
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph(f"<b>Remarks:</b> {d.get('remarks')}", sub_s))
    story.append(Spacer(1, 14 * mm))
    sig = Table([['Prepared By (HR)', 'Checked By (Accounts)', 'Authorized Signatory', 'Employee Acceptance']],
                colWidths=[45.5 * mm] * 4)
    sig.setStyle(TableStyle([
        ('LINEABOVE', (0, 0), (-1, 0), 0.5, colors.HexColor('#94A3B8')),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('FONTSIZE', (0, 0), (-1, 0), 8),
        ('TOPPADDING', (0, 0), (-1, 0), 4),
    ]))
    story.append(sig)
    doc.build(story, onFirstPage=footer_drawer(company), onLaterPages=footer_drawer(company))
    return buf.getvalue()


class ShiftRosterViewSet(viewsets.ModelViewSet):
    serializer_class = ShiftRosterSerializer
    permission_classes = [_HRWrite]

    def get_queryset(self):
        qs = ShiftRoster.objects.all()
        return qs if _is_hr_privileged(self.request.user) else qs.filter(employee_id=self.request.user.id)


class FullFinalSettlementViewSet(viewsets.ModelViewSet):
    serializer_class = FullFinalSettlementSerializer
    permission_classes = [_HRWrite]

    def get_queryset(self):
        qs = FullFinalSettlement.objects.all().order_by('-created_at')
        # Salary figures: only HR sees other people's settlements
        return qs if _is_hr_privileged(self.request.user) else qs.filter(employee_id=self.request.user.id)

    @action(detail=False, methods=['get'], url_path='calculate')
    def calculate(self, request):
        if not _is_hr_privileged(request.user):
            return Response({'error': 'Only HR/Admin can calculate settlements.'}, status=403)
        emp_id = str(request.query_params.get('employee_id') or request.query_params.get('employeeId') or '').strip()
        if not emp_id:
            return Response({'error': 'employee_id is required.'}, status=400)
        emp = User.objects.filter(id=emp_id).first()
        if not emp:
            return Response({'error': f'Employee {emp_id} not found.'}, status=404)
        lwd_str = str(request.query_params.get('last_working_date') or request.query_params.get('lastWorkingDate') or '').strip()
        lwd = eng.parse_date_flex(lwd_str)
        exit_rec = EmployeeExit.objects.filter(employee_id=emp_id).order_by('-id').first()
        if not lwd and exit_rec and exit_rec.last_working_date:
            lwd = exit_rec.last_working_date

        # Real SalaryStructure (prefer effective_from <= LWD, fallback to latest active structure with note)
        struct = None
        note = ''
        if lwd:
            struct = SalaryStructure.objects.filter(employee_id=emp_id, status='Active', effective_from__lte=lwd).order_by('-effective_from').first()
        if not struct:
            struct = SalaryStructure.objects.filter(employee_id=emp_id, status='Active').order_by('-effective_from').first()
            if struct and lwd and struct.effective_from > lwd:
                note = f'Using active salary structure effective {struct.effective_from} (future-dated vs LWD {lwd}).'
        if not struct:
            note = 'No active salary structure found — please set monthly gross / daily rate manually.'

        monthly_gross = Decimal('0')
        if struct:
            monthly_gross = (
                _num(struct.basic_salary) + _num(struct.hra) + _num(struct.conveyance_allowance)
                + _num(struct.medical_allowance) + _num(struct.special_allowance)
                + _num(struct.washing_allowance) + _num(struct.bonus)
            )
        daily_rate = (monthly_gross / Decimal('30')).quantize(Decimal('0.01')) if monthly_gross > 0 else Decimal('0')
        pending_days = lwd.day if lwd else 0
        pending_salary = (daily_rate * Decimal(pending_days)).quantize(Decimal('0.01'))

        # Leave encashment from real PL / EL LeaveBalance
        pl_bal = LeaveBalance.objects.filter(employee_id=emp_id, leave_code__in=['PL', 'EL']).order_by('-updated_at').first()
        if not pl_bal:
            pl_bal = LeaveBalance.objects.filter(employee_id=emp_id, leave_name__icontains='Privilege').order_by('-updated_at').first()
        leave_days = float(pl_bal.available_balance) if pl_bal else 0.0
        leave_amt = (daily_rate * Decimal(str(leave_days))).quantize(Decimal('0.01'))

        # Active loans / advances
        adv_rec = Decimal('0')
        loan_rec = Decimal('0')
        for ln in EmployeeAdvanceLoan.objects.filter(employee_id=emp_id, status='Active'):
            bal = _num(ln.outstanding_balance)
            if bal <= 0:
                continue
            if eng.loan_kind(ln.loan_type) == 'advance':
                adv_rec += bal
            else:
                loan_rec += bal

        # Approved unpaid reimbursements
        reimb = sum((_num(r.amount) for r in ReimbursementExpense.objects.filter(employee_id=emp_id, status='Approved')), Decimal('0'))

        return Response({
            'employeeId': emp.id,
            'employeeName': emp.name or f'{emp.first_name} {emp.last_name}'.strip() or emp.username,
            'department': emp.department_name or '',
            'designation': emp.designation or '',
            'exitId': exit_rec.id if exit_rec else '',
            'lastWorkingDate': lwd.isoformat() if lwd else '',
            'hasStructure': bool(struct),
            'structureId': struct.id if struct else '',
            'structureEffectiveFrom': struct.effective_from.isoformat() if struct else '',
            'monthlyGross': float(monthly_gross),
            'dailyRate': float(daily_rate),
            'pendingSalaryDays': pending_days,
            'pendingSalaryAmount': float(pending_salary),
            'leaveEncashmentDays': leave_days,
            'leaveEncashmentAmount': float(leave_amt),
            'bonusIncentive': 0.0,
            'overtimeAmount': 0.0,
            'reimbursementsAmount': float(reimb),
            'advanceRecovery': float(adv_rec),
            'loanRecovery': float(loan_rec),
            'noticePeriodRecovery': 0.0,
            'otherDeductions': 0.0,
            'note': note,
        })

    @action(detail=True, methods=['post'], url_path='post-accounting')
    def post_accounting(self, request, pk=None):
        if not _is_hr_privileged(request.user):
            return Response({'error': 'Only HR/Admin can post settlements to accounting.'}, status=403)
        obj = self.get_object()
        d = dict(obj.data or {})
        add_total = (
            _num(d.get('pending_salary_amount')) + _num(d.get('leave_encashment_amount'))
            + _num(d.get('bonus_incentive')) + _num(d.get('overtime_amount')) + _num(d.get('reimbursements_amount'))
        )
        loan_total = _num(d.get('advance_recovery')) + _num(d.get('loan_recovery'))
        other_ded = _num(d.get('notice_period_recovery')) + _num(d.get('other_deductions'))
        net = add_total - loan_total - other_ded
        if add_total <= 0:
            return Response({'error': 'Settlement total additions must be greater than zero to post a journal.'}, status=400)
        from apps.accounting.ledger_models import Voucher
        from apps.accounting.posting import get_ledger
        vno = f'FNF-{obj.id}'
        vdate = eng.parse_date_flex(d.get('settlement_date')) or timezone.localdate()
        sal_exp = get_ledger('SALARY EXPENSES', 'Direct Expenses').pk
        sal_pay = get_ledger('Salary Payable', 'Current Liabilities').pk
        loans_led = get_ledger('Loans & Advances (Asset)', 'Loans & Advances (Asset)').pk
        other_led = get_ledger('Other Payroll Deductions', 'Current Liabilities').pk
        lines = [{'ledger_id': sal_exp, 'debit': str(add_total), 'credit': '0'}]
        if net > 0:
            lines.append({'ledger_id': sal_pay, 'debit': '0', 'credit': str(net)})
        elif net < 0:
            lines.append({'ledger_id': sal_pay, 'debit': str(abs(net)), 'credit': '0'})
        if loan_total > 0:
            lines.append({'ledger_id': loans_led, 'debit': '0', 'credit': str(loan_total)})
        if other_ded > 0:
            lines.append({'ledger_id': other_led, 'debit': '0', 'credit': str(other_ded)})
        total_amt = sum((_num(l['debit']) for l in lines), Decimal('0'))
        with transaction.atomic():
            Voucher.objects.update_or_create(voucher_no=vno, defaults={
                'voucher_type': 'Journal', 'voucher_date': vdate, 'status': 'Posted',
                'created_by': getattr(request.user, 'username', '') or 'HR',
                'reference': obj.id,
                'narration': f"F&F Settlement for {d.get('employee_name', obj.employee_id)} ({obj.id})",
                'lines': lines, 'total_amount': total_amt,
            })
            d['accounting_voucher_ref'] = vno
            d['net_final_payable'] = float(net)
            if d.get('payment_status') in (None, '', 'Pending Accounting Clearance', 'Hold'):
                d['payment_status'] = 'Cleared - Posted to Accounts'
            d['cleared_by'] = getattr(request.user, 'username', '') or 'HR'
            d['cleared_at'] = timezone.localdate().isoformat()
            obj.data = d
            obj.save(update_fields=['data'])
        return Response(FullFinalSettlementSerializer(obj).data)

    @action(detail=True, methods=['post'], url_path='mark-paid')
    def mark_paid(self, request, pk=None):
        if not _is_hr_privileged(request.user):
            return Response({'error': 'Only HR/Admin can mark settlements paid.'}, status=403)
        obj = self.get_object()
        d = dict(obj.data or {})
        if not d.get('accounting_voucher_ref'):
            return Response({'error': 'Post the settlement journal to Accounting first before paying.'}, status=400)
        net = _num(d.get('net_final_payable'))
        mode = str(request.data.get('paymentMode') or request.data.get('payment_mode') or 'Bank Transfer')
        bank_ledger = str(request.data.get('bankLedger') or request.data.get('bank_ledger') or '')
        ref = str(request.data.get('paymentRef') or request.data.get('payment_ref') or f'FNFPAY-{obj.id}')
        paid_date = eng.parse_date_flex(request.data.get('paidDate') or request.data.get('paid_date')) or timezone.localdate()
        if net > 0:
            from apps.accounting.ledger_models import Voucher
            from apps.accounting.posting import bank_cash_ledger, get_ledger
            bank = bank_cash_ledger(mode, bank_ledger)
            pay = get_ledger('Salary Payable', 'Current Liabilities')
            Voucher.objects.update_or_create(voucher_no=f'FNFPAY-{obj.id}', defaults={
                'voucher_type': 'Payment', 'voucher_date': paid_date, 'status': 'Posted',
                'created_by': getattr(request.user, 'username', '') or 'HR',
                'reference': ref,
                'narration': f"F&F Paid to {d.get('employee_name', obj.employee_id)} ({obj.id}) via {bank.name}",
                'total_amount': net,
                'lines': [{'ledger_id': pay.pk, 'debit': str(net), 'credit': '0'}, {'ledger_id': bank.pk, 'debit': '0', 'credit': str(net)}],
            })
            d['payment_voucher_ref'] = f'FNFPAY-{obj.id}'
            d['paid_from_ledger'] = bank.name
        d['payment_status'] = 'Paid'
        d['payment_mode'] = mode
        d['payment_ref'] = ref
        d['paid_date'] = paid_date.isoformat()
        obj.data = d
        obj.save(update_fields=['data'])
        return Response(FullFinalSettlementSerializer(obj).data)

    @action(detail=True, methods=['get'], url_path='pdf')
    def pdf(self, request, pk=None):
        from .payroll_views import _company
        obj = self.get_object()
        data = _fnf_pdf_bytes(obj, _company())
        resp = HttpResponse(data, content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="FNF-{obj.id}.pdf"'
        return resp
