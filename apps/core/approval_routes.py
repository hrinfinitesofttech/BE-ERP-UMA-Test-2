"""
Who approves whose requests.

An admin sets an approver per employee (Approval Setup page, User.approver_id). From then on that employee's
requests go to that approver: only they (and the super admin) see and decide them. Employees without an
approver keep the department / role rules of each module.
"""
from django.contrib.auth import get_user_model
from django.db.models import Q
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.rbac_permissions import is_admin, is_super_admin


def full_name(user):
    return (user.get_full_name() or user.get_username()).strip()


def find_user(*values):
    """A requester as the documents store it: an id, a username or a full name."""
    User = get_user_model()
    for value in values:
        value = str(value or '').strip()
        if not value:
            continue
        found = User.objects.filter(Q(id=value) | Q(username__iexact=value)).first()
        if found:
            return found
        first = value.split()[0]
        named = [u for u in User.objects.filter(first_name__icontains=first, is_active=True)
                 if full_name(u).lower() == value.lower()]
        if len(named) == 1:  # two people with one name: do not guess
            return named[0]
    return None


def approver_of(requester):
    if not requester or not requester.approver_id or str(requester.approver_id) == str(requester.id):
        return None
    return get_user_model().objects.filter(id=requester.approver_id, is_active=True).first()


def may_decide(user, requester, default):
    """default = what the module's own rule says; it applies only while no approver is set."""
    approver = approver_of(requester)
    if not approver:
        return bool(default)
    return is_super_admin(user) or str(approver.id) == str(user.id)


def refusal(user, requester, default, message='You do not have permission to decide this request.'):
    """None when the user may approve / reject, else the 403 answer."""
    if may_decide(user, requester, default):
        return None
    approver = approver_of(requester)
    if approver:
        message = f'This request goes to {full_name(approver)} for approval.'
    return Response({'error': message}, status=status.HTTP_403_FORBIDDEN)


def routed_ids(user):
    """Employees who send their requests to this user."""
    return [str(i) for i in get_user_model().objects.filter(approver_id=str(user.id)).values_list('id', flat=True)]


class ApprovalRoutes(APIView):
    """GET the employees and their approvers; POST {user_ids, approver_id} to set (blank = department rules)."""
    permission_classes = [permissions.IsAuthenticated]

    def check_permissions(self, request):
        super().check_permissions(request)
        if not is_admin(request.user):
            self.permission_denied(request, message='Only an admin or the super admin can manage approvals.')

    def get(self, request):
        users = get_user_model().objects.filter(is_active=True).order_by('first_name', 'last_name')
        return Response({'users': [{
            'id': str(u.id), 'name': full_name(u), 'username': u.username,
            'department': u.department_name or '', 'designation': u.designation or '',
            'role_type': u.role_type, 'is_superuser': bool(u.is_superuser),
            'is_family_member': bool(getattr(u, 'is_family_member', False)), 'approver_id': u.approver_id or '',
        } for u in users]})

    def post(self, request):
        User = get_user_model()
        ids = request.data.get('user_ids') or []
        approver_id = str(request.data.get('approver_id') or '')
        if not isinstance(ids, list) or not ids:
            return Response({'error': 'Select at least one employee.'}, status=status.HTTP_400_BAD_REQUEST)
        approver = None
        if approver_id:
            approver = User.objects.filter(id=approver_id, is_active=True).first()
            if not approver:
                return Response({'error': 'That approver is not an active employee.'}, status=status.HTTP_400_BAD_REQUEST)
        targets = User.objects.filter(id__in=ids)
        if not is_super_admin(request.user) and targets.filter(id=request.user.id).exists():
            return Response({'error': 'You cannot choose your own approver. Ask the super admin.'},
                            status=status.HTTP_403_FORBIDDEN)
        if approver:
            targets = targets.exclude(id=approver.id)  # nobody approves their own requests
        changed = targets.update(approver_id=approver_id)  # not save(): nothing else about the employee changes
        try:
            from apps.core.models import AuditLog
            AuditLog.objects.create(
                user_name=full_name(request.user), action='UPDATE', module='Approval Setup',
                record_id=approver_id or '-',
                notes=f"{changed} employee(s) now send approvals to {full_name(approver) if approver else 'their department rules'}: {', '.join(map(str, ids))}")
        except Exception:
            pass
        return Response({'updated': changed})
