"""
UmaERP Core Approval Security & Workflow Governance
Provides strict role-based, department-based authorization,
state machine transition guards, audit logging, and immutability controls.
"""
from datetime import datetime
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from apps.core.models import AuditLog


APPROVED_STATUSES = {'approved', 'approve'}
REJECTED_STATUSES = {'rejected', 'reject', 'disapproved', 'disapprove'}


def get_current_user_info(request):
    """
    Extracts authenticated user or parsed test identity from request.
    """
    user = getattr(request, 'user', None) or getattr(request, '_force_auth_user', None)
    if user and (getattr(user, 'is_authenticated', False) or getattr(request, '_force_auth_user', None) is not None):
        dept = getattr(user, 'department_name', '') or (user.department.name if getattr(user, 'department', None) else '')
        role = getattr(user, 'role_name', '') or (user.role_profile.name if getattr(user, 'role_profile', None) else '')
        return {
            'is_authenticated': True,
            'is_superuser': getattr(user, 'is_superuser', False),
            'is_staff': getattr(user, 'is_staff', False),
            'username': getattr(user, 'username', 'user'),
            'name': getattr(user, 'name', user.username),
            'department': dept or 'General',
            'role': role or 'User',
            'user_obj': user,
        }
    
    # Header / body based identities are for local testing only. They must never be
    # honoured in production, otherwise any client could claim an approver role.
    from django.conf import settings as _dj_settings
    if not (_dj_settings.DEBUG or getattr(_dj_settings, 'ALLOW_SIMULATED_USERS', False)):
        return {
            'is_authenticated': False, 'is_superuser': False, 'is_staff': False,
            'username': 'Anonymous', 'name': 'Anonymous', 'department': '', 'role': '',
            'user_obj': None,
        }

    req_data = getattr(request, 'data', {}) or {}
    sim_user = request.headers.get('X-Simulate-User') if hasattr(request, 'headers') else None
    if not sim_user and isinstance(req_data, dict):
        sim_user = req_data.get('_test_user')
    if sim_user:
        return {
            'is_authenticated': True,
            'is_superuser': sim_user.get('is_superuser', False),
            'is_staff': sim_user.get('is_staff', False),
            'username': sim_user.get('username', 'test_user'),
            'name': sim_user.get('name', 'Test User'),
            'department': sim_user.get('department', 'General'),
            'role': sim_user.get('role', 'User'),
            'user_obj': None,
        }

    # Also support role & department headers
    header_role = None
    header_dept = None
    header_name = None
    if hasattr(request, 'headers'):
        header_role = request.headers.get('X-User-Role')
        header_dept = request.headers.get('X-User-Department')
        header_name = request.headers.get('X-User-Name')
    if not header_role and hasattr(request, 'META'):
        header_role = request.META.get('HTTP_X_USER_ROLE')
        header_dept = request.META.get('HTTP_X_USER_DEPARTMENT')
        header_name = request.META.get('HTTP_X_USER_NAME')

    if header_role or header_dept or header_name:
        return {
            'is_authenticated': True,
            'is_superuser': False,
            'is_staff': False,
            'username': header_name or 'header_user',
            'name': header_name or 'Authorized User',
            'department': header_dept or 'Sales',
            'role': header_role or 'Sales Manager',
            'user_obj': None,
        }

    return {
        'is_authenticated': False,
        'is_superuser': False,
        'is_staff': False,
        'username': 'Anonymous',
        'name': 'Anonymous',
        'department': '',
        'role': '',
        'user_obj': None,
    }


def validate_approval_permission(request, allowed_departments=None, allowed_roles=None, requester=None):
    """
    Validates if the user executing approve/reject is authorized:
    - Admin (superuser/staff/Admin role) -> ALWAYS ALLOWED
    - Authorized approver (matches department AND has approver role) -> ALLOWED
    - Unauthenticated -> 401 UNAUTHORIZED
    - Normal user without approver role -> 403 FORBIDDEN
    - Wrong department user -> 403 FORBIDDEN
    """
    user_info = get_current_user_info(request)
    
    if not user_info['is_authenticated']:
        return False, Response({
            'error': 'Authentication required to approve or reject records.',
            'code': 'UNAUTHENTICATED'
        }, status=status.HTTP_401_UNAUTHORIZED), user_info

    # 0. A chosen approver (Approval Setup) goes before the department rules
    user = user_info.get('user_obj')
    if user:
        from apps.core.approval_routes import approver_of, refusal
        from apps.core.rbac_permissions import is_admin as admin_account
        if approver_of(requester):
            denied = refusal(user, requester, False)
            return (False, denied, user_info) if denied else (True, None, user_info)
        if admin_account(user):
            return True, None, user_info

    # 1. Admin bypass (only exact top-level management, NOT 'Project Management' / 'Documents Management')
    dept_clean = user_info['department'].strip().lower()
    top_mgmt = dept_clean in {'management', 'top management', 'executive', 'director', 'directors', 'admin', 'administration', 'founder', 'owner'}
    is_admin = (
        user_info['is_superuser'] or 
        user_info['is_staff'] or 
        user_info['username'].lower() in {'admin', 'superadmin'} or
        'admin' in user_info['role'].lower() or
        top_mgmt or
        'management' in user_info['role'].lower() and 'project' not in user_info['role'].lower() and 'document' not in user_info['role'].lower()
    )
    if is_admin:
        return True, None, user_info

    user_dept = user_info['department'].lower()
    user_role = user_info['role'].lower()

    # 2. Check department
    if allowed_departments:
        allowed_depts_lower = [d.lower() for d in allowed_departments]
        dept_ok = any(
            top_mgmt if d == 'management' else d in user_dept
            for d in allowed_depts_lower
        )
        if not dept_ok:
            return False, Response({
                'error': f"Permission denied: Department '{user_info['department']}' is not authorized to approve this document. Required: {', '.join(allowed_departments)}",
                'code': 'WRONG_DEPARTMENT'
            }, status=status.HTTP_403_FORBIDDEN), user_info

    # 3. Check role (Approver authority)
    approver_keywords = {'manager', 'approver', 'head', 'lead', 'director', 'officer', 'engineer'}
    if allowed_roles:
        allowed_roles_lower = [r.lower() for r in allowed_roles]
        if not any(r in user_role for r in allowed_roles_lower):
            return False, Response({
                'error': f"Permission denied: User role '{user_info['role']}' is not authorized to approve.",
                'code': 'NOT_AN_APPROVER'
            }, status=status.HTTP_403_FORBIDDEN), user_info
    else:
        if not any(k in user_role for k in approver_keywords):
            return False, Response({
                'error': f"Permission denied: Standard user '{user_info['username']}' lacks approver authority.",
                'code': 'NOT_AN_APPROVER'
            }, status=status.HTTP_403_FORBIDDEN), user_info

    return True, None, user_info


def validate_approval_transition(current_status, action):
    """
    Guards state transitions:
    - Double approval
    - Double rejection
    - Approve rejected record
    - Reject approved record
    """
    stat = (current_status or '').strip().lower()
    act = action.strip().lower()

    if act == 'approve':
        if stat in APPROVED_STATUSES:
            return False, Response({
                'error': 'Cannot approve an already approved record. Operation rejected.',
                'code': 'ALREADY_APPROVED'
            }, status=status.HTTP_400_BAD_REQUEST)
        if stat in REJECTED_STATUSES:
            return False, Response({
                'error': 'Cannot approve a rejected record. Please create a new revision or reset to draft first.',
                'code': 'INVALID_STATE_TRANSITION'
            }, status=status.HTTP_400_BAD_REQUEST)

    elif act in ('reject', 'disapprove'):
        if stat in REJECTED_STATUSES:
            return False, Response({
                'error': 'Cannot reject an already rejected record. Operation rejected.',
                'code': 'ALREADY_REJECTED'
            }, status=status.HTTP_400_BAD_REQUEST)
        if stat in APPROVED_STATUSES:
            return False, Response({
                'error': 'Cannot reject an already approved record. Please cancel or issue an amendment first.',
                'code': 'INVALID_STATE_TRANSITION'
            }, status=status.HTTP_400_BAD_REQUEST)

    return True, None


def validate_edit_safety(instance, request_data):
    """
    Validates whether an approved or rejected record can be edited.
    Prevents modifying core data of approved or rejected records.
    """
    stat = getattr(instance, 'status', '').strip().lower()
    
    # Allow status updates or internal workflow transitions
    business_mutation = False
    workflow_keys = {
        'status', 'remarks', 'approval_notes', 'rejection_reason', 'approved_by', 'revisions',
        'approvalNotes', 'rejectionReason', 'approvedBy',
        'drawingFileName', 'drawing_file_name', 'drawingTitle', 'drawing_title',
        'drawingNumber', 'drawing_number', 'drawingCategory', 'drawing_category',
        'drawingFormat', 'drawing_format', 'fileSize', 'file_size',
        'fileUrl', 'file_url', 'attachments', 'completedDate', 'completed_date',
        'completedBy', 'completed_by',
        'activeRevision', 'active_revision',   # a newer drawing may be attached to a completed design job
    }
    
    for key in request_data.keys():
        if key not in workflow_keys and not key.startswith('_'):
            business_mutation = True
            break

    if business_mutation:
        if stat in APPROVED_STATUSES:
            return False, Response({
                'error': f"Cannot edit an approved record ('{getattr(instance, 'id', '')}'). Modifications are locked.",
                'code': 'RECORD_LOCKED_APPROVED'
            }, status=status.HTTP_400_BAD_REQUEST)
        if stat in REJECTED_STATUSES:
            return False, Response({
                'error': f"Cannot edit a rejected record ('{getattr(instance, 'id', '')}'). Please create a new revision.",
                'code': 'RECORD_LOCKED_REJECTED'
            }, status=status.HTTP_400_BAD_REQUEST)

    return True, None


def log_approval_audit(user_info, action, module, page, record_id, notes=''):
    """
    Creates an immutable AuditLog entry for approval/rejection actions.
    """
    try:
        AuditLog.objects.create(
            user_id=user_info.get('username') or 'admin',
            user_name=user_info.get('name') or user_info.get('username') or 'Admin User',
            role=user_info.get('role') or 'Admin',
            department=user_info.get('department') or 'General',
            action=action.upper(),
            module=module,
            page=page,
            record_id=str(record_id),
            notes=notes or f"{action.capitalize()} executed by {user_info.get('username')}"
        )
    except Exception:
        pass
