"""
GET /api/approvals-inbox/ : everything that is waiting for THIS user's decision, from all modules.

It only lists; accepting / rejecting still goes through each module's own endpoint, which applies its own checks.
"""
import logging

from django.apps import apps as django_apps
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.approval_routes import find_user, may_decide, routed_ids
from apps.core.rbac_permissions import is_admin, is_department_manager, is_super_admin

log = logging.getLogger(__name__)
LIMIT = 50


def model(label):
    return django_apps.get_model(label)


def item(kind, label, obj, ref, title, detail, by, at, approve, reject, open_url=''):
    # open_url: a request that must be looked at on its own page first (no quick Accept: approve is empty)
    return {'key': f'{kind}-{obj.pk}', 'type': kind, 'label': label, 'ref': str(ref or ''), 'title': str(title or ''),
            'detail': str(detail or ''), 'requested_by': str(by or ''), 'date': str(at or '')[:10],
            'approve': approve, 'reject': reject, 'open_url': open_url}


def mine(user, requester, default):
    """Is this request waiting for this user? Nobody but an admin decides their own."""
    if requester and str(requester.id) == str(user.id) and not is_admin(user):
        return False
    return may_decide(user, requester, default)


def team_ids(user):
    """Employees of the manager's own department."""
    name = (getattr(user, 'department_name', '') or '').strip()
    if not name:
        return []
    users = model('authentication.User').objects.filter(department_name__iexact=name)
    return [str(i) for i in users.values_list('id', flat=True)]


def attendance_requests(user):
    """Leave, missed punch, overtime ... : the admin sees all, a department head sees the own team."""
    admin = is_admin(user)
    manager = is_department_manager(user)
    leaves = manager or getattr(user, 'can_approve_leaves', False)
    attendance = manager or getattr(user, 'can_manage_attendance', False)
    if not (admin or leaves or attendance or routed_ids(user)):
        return
    team = set() if admin else set(team_ids(user))
    sources = [
        (leaves, 'hr.LeaveRequest', 'leave', 'Leave', 'leave-requests', 'leave_number',
         lambda r: (f'{r.leave_name}: {r.number_of_days} day(s)', f'{r.from_date} to {r.to_date} · {r.reason}')),
        (manager, 'hr.WFHRequest', 'wfh', 'Work From Home', 'wfh-requests', 'wfh_number',
         lambda r: (f'{r.number_of_days} day(s)', f'{r.from_date} to {r.to_date} · {r.reason}')),
        (attendance, 'hr.MissedPunchRequest', 'missed-punch', 'Missed Punch', 'missed-punches', 'request_number',
         lambda r: (f'Punch for {r.date}', r.reason)),
        (attendance, 'hr.AttendanceRegularization', 'regularization', 'Attendance Correction', 'regularizations', 'regularization_no',
         lambda r: (f'{r.date}: {r.original_status} → {r.requested_status}', r.reason)),
        (attendance, 'hr.OvertimeRecord', 'overtime', 'Overtime', 'overtime-records', 'overtime_no',
         lambda r: (f'{r.overtime_hours} hour(s) on {r.date}', r.reason)),
        (attendance, 'hr.EarlyCheckoutRequest', 'early-checkout', 'Early Checkout', 'early-checkouts', 'request_number',
         lambda r: (f'Early checkout on {r.date}', r.reason)),
    ]
    for allowed, label, kind, name, path, ref, describe in sources:
        try:
            rows = model(label).objects.filter(status__iexact='Pending')
            shown = 0
            # nobody decides their own request here
            for r in rows.exclude(employee_id=str(user.id)).order_by('-pk'):
                default = admin or (allowed and str(r.employee_id) in team)
                if shown >= LIMIT or not may_decide(user, find_user(r.employee_id), default):
                    continue
                shown += 1
                title, detail = describe(r)
                yield item(kind, name, r, getattr(r, ref), f'{r.employee_name} — {title}', detail, r.employee_name,
                           getattr(r, 'created_at', None) or getattr(r, 'date', None) or getattr(r, 'from_date', None),
                           f'/{path}/{r.pk}/approve/', f'/{path}/{r.pk}/reject/')
        except Exception:
            log.exception('approvals inbox: %s', label)


def nesting(user):
    from apps.nesting.views import can_approve, is_self_request
    default = can_approve(user)
    for w in model('nesting.NestingWork').objects.filter(status='requested')[:LIMIT]:
        # Maker-checker: nobody approves their own cutting work (even admins).
        if is_self_request(user, w):
            continue
        if not mine(user, find_user(w.requested_by_id, w.requested_by), default):
            continue
        plates = ', '.join(f'{u.sheet.sheet_no} {u.sheet.material} {u.sheet.thickness_mm:g}mm × {u.quantity - u.returned_qty}'
                           for u in w.uses.select_related('sheet') if u.quantity > u.returned_qty)
        # a plate of design parts is approved only after its drawings and images are checked on the Cutting Work page
        parts = w.lines.exists()
        yield item('nesting', 'Nesting Cutting', w, w.number, f'{w.task_name} × {w.quantity}',
                   ' · '.join(x for x in (w.project_name or w.customer_name, plates and f'Plate: {plates}') if x), w.requested_by, w.requested_at,
                   '' if parts else f'/nesting/works/{w.pk}/accept/', f'/nesting/works/{w.pk}/reject/',
                   f'/nesting/cutting?check={w.pk}' if parts else '')


def quotations(user):
    from apps.crm.quotation_approval import approval_of, can_approve, find_revision, is_self_quotation, number_of
    default = can_approve(user)
    # a new quotation is saved as "internal_review": that is the state waiting for approval
    waiting = ['internal_review', 'pending_approval', 'submitted']
    for q in model('crm.Quotation').objects.filter(status__in=waiting).order_by('-pk')[:LIMIT]:
        rev = find_revision(q)
        # Skip if this active revision already has a valid approval record (prevents stale "already approved" errors)
        if rev is not None and approval_of(q, rev):
            continue
        # Strict maker-checker: nobody sees their own quotation in My Approvals (even admins / CRM head)
        if is_self_quotation(user, q, rev):
            continue
        if not may_decide(user, find_user(q.sales_person_id, q.sales_person_name), default):
            continue
        rev_label = f' ({number_of(rev)})' if rev is not None else ''
        yield item('quotation', 'Quotation', q, f'{q.quotation_number}{rev_label}', q.customer_name,
                   f'₹ {q.grand_total or q.total_amount:,.0f}',
                   q.sales_person_name, q.date, f'/quotations/{q.pk}/approve/', f'/quotations/{q.pk}/reject/',
                   f'/crm/quotations/{q.pk}')


def purchase(user):
    manager = is_department_manager(user)
    department = (getattr(user, 'department_name', '') or '').lower()
    requisitions = manager and (is_admin(user) or any(w in department for w in ('purchase', 'store', 'production')))
    for r in model('purchase.PurchaseRequisition').objects.filter(status__in=['pending_approval', 'submitted']).order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(r.requested_by), requisitions):
            continue
        yield item('purchase-requisition', 'Purchase Requisition', r, r.pr_number, f'{r.department} — {r.job_number or r.pr_number}',
                   f'Estimated ₹ {r.total_estimated_cost:,.0f} · needed by {r.required_by_date}', r.requested_by, r.request_date,
                   f'/purchase-requisitions/{r.pk}/approve/', f'/purchase-requisitions/{r.pk}/reject/')
    orders = manager and (is_admin(user) or 'purchase' in department)
    for o in model('purchase.PurchaseOrder').objects.filter(status='pending_approval').order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(o.prepared_by), orders):
            continue
        yield item('purchase-order', 'Purchase Order', o, o.po_number, o.supplier_name, f'Job {o.job_number or "-"}',
                   o.prepared_by, o.date, f'/purchase-orders/{o.pk}/approve/', f'/purchase-orders/{o.pk}/reject/')


def payments(user):
    """Accounting maker-checker: listed only if this user may give the next approval."""
    from apps.accounting import finance_posting as FP
    sources = [
        ('accounting.PaymentRequest', 'Pending', 'payment', 'Payment Request', 'payment-requests', 'request_no',
         lambda r: (r.supplier_name or r.department, r.amount, r.requested_by, r.due_date)),
        ('accounting.PartnerTransaction', 'Requested', 'partner', 'Partner Withdrawal', 'partner-transactions', 'txn_no',
         lambda r: (str(r.partner), r.amount, r.created_by, r.txn_date)),
    ]
    for label, pending, kind, name, path, ref, describe in sources:
        for r in model(label).objects.filter(status=pending).order_by('-pk')[:LIMIT]:
            title, amount, by, at = describe(r)
            _, problem = FP.add_approval(list(r.approvals or []), user, FP.approval_requirements(amount))
            if not problem:
                yield item(kind, name, r, getattr(r, ref), title, f'₹ {amount:,.0f}', by, at,
                           f'/accounting/{path}/{r.pk}/approve/', f'/accounting/{path}/{r.pk}/reject/')


def design(user):
    department = (getattr(user, 'department_name', '') or '').lower()
    default = is_admin(user) or (is_department_manager(user) and 'design' in department)
    for j in model('designer.DesignJob').objects.filter(status__in=['submitted', 'under_review', 'pending_approval']).order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(j.assigned_designer), default):
            continue
        number = getattr(j, 'design_job_number', '') or j.pk
        yield item('design', 'Design Approval', j, number, getattr(j, 'product_name', '') or number,
                   getattr(j, 'job_number', ''), j.assigned_designer, getattr(j, 'due_date', ''),
                   f'/design-jobs/{j.pk}/approve/', f'/design-jobs/{j.pk}/reject/')


def history_item(kind, label, obj, ref, title, detail, by, at, decision, reason='', open_url=''):
    return {
        'key': f'{kind}-{obj.pk}-{decision.lower()}',
        'type': kind,
        'label': label,
        'ref': str(ref or ''),
        'title': str(title or ''),
        'detail': str(detail or ''),
        'requested_by': str(by or ''),
        'date': str(at or '')[:10],
        'status': decision,  # 'Approved' | 'Rejected'
        'reason': str(reason or ''),
        'open_url': open_url,
    }


def history_quotations(user):
    from apps.crm.quotation_approval import can_approve
    default = can_approve(user)
    decided = ['approved', 'rejected', 'sent', 'accepted']
    for q in model('crm.Quotation').objects.filter(status__in=decided).order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(q.sales_person_id, q.sales_person_name), default):
            continue
        is_rej = (q.status or '').lower() == 'rejected'
        decision = 'Rejected' if is_rej else 'Approved'
        reason = q.rejection_reason if is_rej else ''
        at = getattr(q, 'approved_at', None) or getattr(q, 'updated_at', None) or q.date
        yield history_item('quotation', 'Quotation', q, q.quotation_number, q.customer_name,
                           f'₹ {q.grand_total or q.total_amount:,.0f}', q.sales_person_name, at,
                           decision, reason, f'/crm/quotations/{q.pk}')


def history_nesting(user):
    from apps.nesting.views import can_approve
    default = can_approve(user)
    for w in model('nesting.NestingWork').objects.filter(status__in=['accepted', 'rejected', 'cutting', 'done']).order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(w.requested_by_id, w.requested_by), default):
            continue
        is_rej = w.status == 'rejected'
        decision = 'Rejected' if is_rej else 'Approved'
        reason = getattr(w, 'reject_reason', '') if is_rej else ''
        at = getattr(w, 'decided_at', None) or getattr(w, 'updated_at', None) or w.requested_at
        yield history_item('nesting', 'Nesting Cutting', w, w.number, f'{w.task_name} × {w.quantity}',
                           w.project_name or w.customer_name, w.requested_by, at, decision, reason,
                           f'/nesting/cutting?check={w.pk}')


def history_purchase(user):
    manager = is_department_manager(user)
    department = (getattr(user, 'department_name', '') or '').lower()
    req_ok = manager and (is_admin(user) or any(w in department for w in ('purchase', 'store', 'production')))
    for r in model('purchase.PurchaseRequisition').objects.filter(status__in=['approved', 'rejected']).order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(r.requested_by), req_ok):
            continue
        is_rej = (r.status or '').lower() == 'rejected'
        reason = getattr(r, 'rejection_reason', '') or getattr(r, 'remarks', '') if is_rej else ''
        yield history_item('purchase-requisition', 'Purchase Requisition', r, r.pr_number,
                           f'{r.department} — {r.job_number or r.pr_number}',
                           f'Estimated ₹ {r.total_estimated_cost:,.0f}', r.requested_by,
                           getattr(r, 'updated_at', None) or r.request_date,
                           'Rejected' if is_rej else 'Approved', reason)
    po_ok = manager and (is_admin(user) or 'purchase' in department)
    for o in model('purchase.PurchaseOrder').objects.filter(status__in=['approved', 'rejected']).order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(o.prepared_by), po_ok):
            continue
        is_rej = (o.status or '').lower() == 'rejected'
        reason = getattr(o, 'rejection_reason', '') or getattr(o, 'remarks', '') if is_rej else ''
        yield history_item('purchase-order', 'Purchase Order', o, o.po_number, o.supplier_name,
                           f'Job {o.job_number or "-"}', o.prepared_by,
                           getattr(o, 'updated_at', None) or o.date,
                           'Rejected' if is_rej else 'Approved', reason)


def history_attendance(user):
    admin = is_admin(user)
    manager = is_department_manager(user)
    leaves = manager or getattr(user, 'can_approve_leaves', False)
    attendance = manager or getattr(user, 'can_manage_attendance', False)
    if not (admin or leaves or attendance or routed_ids(user)):
        return
    team = set() if admin else set(team_ids(user))
    sources = [
        (leaves, 'hr.LeaveRequest', 'leave', 'Leave', 'leave_number', lambda r: f'{r.leave_name}: {r.number_of_days} day(s)'),
        (manager, 'hr.WFHRequest', 'wfh', 'Work From Home', 'wfh_number', lambda r: f'{r.number_of_days} day(s)'),
        (attendance, 'hr.MissedPunchRequest', 'missed-punch', 'Missed Punch', 'request_number', lambda r: f'Punch for {r.date}'),
        (attendance, 'hr.AttendanceRegularization', 'regularization', 'Attendance Correction', 'regularization_no', lambda r: f'{r.date}: {r.original_status} → {r.requested_status}'),
        (attendance, 'hr.OvertimeRecord', 'overtime', 'Overtime', 'overtime_no', lambda r: f'{r.overtime_hours} hour(s) on {r.date}'),
        (attendance, 'hr.EarlyCheckoutRequest', 'early-checkout', 'Early Checkout', 'request_number', lambda r: f'Early checkout on {r.date}'),
    ]
    for allowed, label, kind, name, ref, describe in sources:
        try:
            rows = model(label).objects.filter(status__in=['Approved', 'Rejected', 'approved', 'rejected']).order_by('-pk')[:LIMIT]
            for r in rows:
                default = admin or (allowed and str(r.employee_id) in team)
                if not may_decide(user, find_user(r.employee_id), default):
                    continue
                is_rej = str(r.status or '').lower() == 'rejected'
                reason = (getattr(r, 'manager_remarks', '') or getattr(r, 'admin_remarks', '') or getattr(r, 'rejection_reason', '') or '') if is_rej else ''
                at = getattr(r, 'updated_at', None) or getattr(r, 'created_at', None) or getattr(r, 'date', None) or getattr(r, 'from_date', None)
                yield history_item(kind, name, r, getattr(r, ref), f'{r.employee_name} — {describe(r)}',
                                   getattr(r, 'reason', ''), r.employee_name, at,
                                   'Rejected' if is_rej else 'Approved', reason)
        except Exception:
            log.exception('approvals history: %s', label)


def history_design(user):
    department = (getattr(user, 'department_name', '') or '').lower()
    default = is_admin(user) or (is_department_manager(user) and 'design' in department)
    for j in model('designer.DesignJob').objects.filter(status__in=['approved', 'released_to_production', 'rejected']).order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(j.assigned_designer), default):
            continue
        is_rej = (j.status or '').lower() == 'rejected'
        number = getattr(j, 'design_job_number', '') or j.pk
        reason = getattr(j, 'rejection_reason', '') or '' if is_rej else ''
        yield history_item('design', 'Design Approval', j, number, getattr(j, 'product_name', '') or number,
                           getattr(j, 'job_number', ''), j.assigned_designer,
                           getattr(j, 'updated_at', None) or getattr(j, 'due_date', ''),
                           'Rejected' if is_rej else 'Approved', reason)


def payroll(user):
    """Pending Draft PayrollRecord rows routed via Approval Setup and maker-checker."""
    from apps.hr.payroll_engine import maker_of
    default = is_admin(user)
    if not (default or routed_ids(user)):
        return
    rows = model('hr.PayrollRecord').objects.filter(status='Draft').order_by('-period_ym', 'employee_name')[:LIMIT]
    for r in rows:
        maker = maker_of(r)
        if maker and maker.lower() == (user.username or '').lower():
            continue
        if not mine(user, find_user(r.employee_id), default):
            continue
        yield item(
            'payroll', 'Payroll', r, r.payroll_number,
            f'{r.employee_name} — {r.month_year}',
            f'Net ₹ {r.net_salary:,.2f} · Paid {r.paid_days:g}d / LOP {r.loss_of_pay_days:g}d',
            maker or 'HR Payroll', r.processed_date,
            '' if float(r.net_salary or 0) < 0 else f'/payroll-records/{r.pk}/approve/',
            f'/hr/payroll-approvals',
            '/hr/payroll-approvals',
        )


def history_payroll(user):
    default = is_admin(user)
    if not (default or routed_ids(user)):
        return
    rows = model('hr.PayrollRecord').objects.filter(status__in=['Approved', 'Paid']).order_by('-period_ym', '-pk')[:LIMIT]
    for r in rows:
        if not mine(user, find_user(r.employee_id), default):
            continue
        yield history_item(
            'payroll', 'Payroll', r, r.payroll_number,
            f'{r.employee_name} — {r.month_year}',
            f'Net ₹ {r.net_salary:,.2f} · {r.status}',
            r.approved_by or 'HR Payroll', r.paid_date or r.processed_date,
            'Approved', '', '/hr/payroll-approvals',
        )


def approval_center(user):
    for a in model('integration.ApprovalItem').objects.filter(status__iexact='Pending').order_by('-pk')[:LIMIT]:
        if not mine(user, find_user(a.requester_name), is_admin(user)):
            continue
        yield item('general', 'Approval', a, a.record_number, a.title, a.related_job_number, a.requester_name, a.request_date,
                   f'/approvals/{a.pk}/approve/', f'/approvals/{a.pk}/reject/')


class ApprovalsInbox(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        user = request.user
        found = []
        for source in (nesting, attendance_requests, quotations, purchase, payments, design, payroll, approval_center):
            try:
                found.extend(source(user))
            except Exception:
                log.exception('approvals inbox: %s', source.__name__)
        history = []
        for source in (history_quotations, history_nesting, history_purchase, history_attendance, history_design, history_payroll):
            try:
                history.extend(source(user))
            except Exception:
                log.exception('approvals history: %s', source.__name__)
        history.sort(key=lambda h: str(h.get('date') or ''), reverse=True)
        approver = bool(is_department_manager(user) or getattr(user, 'can_approve_leaves', False)
                        or getattr(user, 'can_manage_attendance', False) or routed_ids(user))
        return Response({'is_approver': approver or bool(found), 'items': found, 'history': history[:100]})
