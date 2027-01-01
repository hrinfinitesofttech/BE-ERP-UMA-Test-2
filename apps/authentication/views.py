from datetime import datetime
from django.contrib.auth import authenticate
from django.db.models import Q
from rest_framework import viewsets, permissions, status
from rest_framework.decorators import action
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied, NotAuthenticated, NotFound, ValidationError
from rest_framework_simplejwt.tokens import RefreshToken

from .models import User
from .serializers import UserSerializer
from apps.organization.models import Department, Role
from apps.core.rbac_permissions import (
    is_super_admin,
    is_admin,
    is_department_manager,
    compute_effective_permissions,
    IsAdminOrSuperAdmin,
)


# The screen decides what a person may open from these (a role name of "Super Admin" or a designation with
# "manager" in it counts), so nobody except a Super Admin may set them on their own account.
SELF_IDENTITY_FIELDS = (
    'role', 'role_name', 'roleName', 'role_id', 'roleId', 'role_profile', 'roleProfile', 'designation',
    'is_family_member', 'isFamilyMember', 'is_superuser', 'isSuperuser', 'is_staff', 'isStaff',
    'department', 'department_id', 'departmentId', 'department_name', 'departmentName',
)


def guard_account_changes(actor, data, target=None):
    """The incoming employee data with everything the actor has no authority to change removed or refused."""
    if is_super_admin(actor):
        return data
    data = data.copy() if hasattr(data, 'copy') else dict(data)
    for field in ('is_superuser', 'isSuperuser', 'is_staff', 'isStaff'):
        data.pop(field, None)
    for field in ('role', 'role_name', 'roleName'):
        if 'super admin' in str(data.get(field) or '').lower():
            raise PermissionDenied("Only a Super Admin can give the Super Admin role.")
    role_id = data.get('role_id') or data.get('roleId')
    if role_id and Role.objects.filter(id=role_id, name__icontains='super admin').exists():
        raise PermissionDenied("Only a Super Admin can give the Super Admin role.")
    if target is not None and str(target.id) == str(actor.id):
        for field in SELF_IDENTITY_FIELDS:
            data.pop(field, None)
    return data


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        username = request.data.get('username', '').strip()
        password = request.data.get('password', '').strip()

        if not username or not password:
            return Response(
                {'error': 'Username and password are required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Look up user by username, email, or id
        user = User.objects.filter(username__iexact=username).first()
        if not user:
            user = User.objects.filter(email__iexact=username).first()
        if not user:
            user = User.objects.filter(id__iexact=username).first()

        if not user:
            return Response(
                {'error': 'Invalid username or password.'},
                status=status.HTTP_401_UNAUTHORIZED
            )

        if not user.is_active or getattr(user, 'status', 'active') == 'inactive':
            return Response(
                {'error': 'This employee account has been deactivated. Please contact your system administrator.'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Authenticate user strictly with password
        authenticated_user = authenticate(username=user.username, password=password)
        if not authenticated_user and user.check_password(password):
            authenticated_user = user

        if not authenticated_user:
            return Response(
                {'error': 'Invalid username or password'},
                status=status.HTTP_401_UNAUTHORIZED
            )
        user = authenticated_user

        # Ensure user has non-empty primary key ID for SimpleJWT
        if not user.id:
            safe_id = f"EMP-{user.username}" if user.is_staff else f"USR-{user.username}"
            try:
                from django.db import connection
                with connection.cursor() as cursor:
                    cursor.execute("UPDATE authentication_user SET id = %s WHERE id = '' AND username = %s;", [safe_id, user.username])
                user.refresh_from_db()
            except Exception:
                pass

        # Update last login
        now_str = datetime.now().strftime('%Y-%m-%d %I:%M %p')
        user.last_login_str = now_str
        user.save(update_fields=['last_login_str'])

        refresh = RefreshToken.for_user(user)

        user_data = UserSerializer(user).data
        user_data['effective_permissions'] = compute_effective_permissions(user)

        # Audit log for login
        try:
            from apps.core.models import AuditLog
            admin_name = getattr(user, 'name', user.username)
            AuditLog.objects.create(
                user_id=user.id,
                user_name=admin_name,
                action='LOGIN',
                module='Authentication',
                description=f"User {user.username} logged in successfully.",
                metadata={'ip': request.META.get('REMOTE_ADDR')},
            )
        except Exception:
            pass

        return Response({
            'success': True,
            'user': user_data,
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        }, status=status.HTTP_200_OK)


class LogoutView(APIView):
    """
    Secure server-side logout:
    - Blacklists the refresh token in SimpleJWT token_blacklist
    - Records an audit log entry
    - Returns 200 OK
    """
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        refresh_token = request.data.get('refresh') or request.data.get('refresh_token')
        if refresh_token:
            try:
                token = RefreshToken(refresh_token)
                token.blacklist()
            except Exception:
                # Token may be expired or already blacklisted
                pass

        user = getattr(request, 'user', None)
        if user and user.is_authenticated:
            try:
                from apps.core.models import AuditLog
                user_name = getattr(user, 'name', user.username)
                AuditLog.objects.create(
                    user_id=user.id,
                    user_name=user_name,
                    action='LOGOUT',
                    module='Authentication',
                    description=f"User {user.username} logged out.",
                    metadata={'ip': request.META.get('REMOTE_ADDR')},
                )
            except Exception:
                pass

        return Response({'success': True, 'message': 'Logged out successfully.'}, status=status.HTTP_200_OK)



class CurrentUserView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        data = UserSerializer(request.user).data
        data['effective_permissions'] = compute_effective_permissions(request.user)
        return Response(data)

    def patch(self, request):
        # Employees cannot elevate their own role, scope, or permissions via profile edit
        disallowed_fields = [
            'role_type', 'roleType', 'data_scope', 'dataScope',
            'assigned_modules', 'assignedModules',
            'custom_permissions', 'customPermissions',
            'explicit_restrictions', 'explicitRestrictions',
            'can_assign_tasks', 'canAssignTasks',
            'can_approve_leaves', 'canApproveLeaves',
            'can_manage_attendance', 'canManageAttendance',
            'is_active', 'isActive', 'is_superuser', 'is_staff',
        ]
        if not is_super_admin(request.user):
            for field in disallowed_fields:
                if field in request.data:
                    raise PermissionDenied(f"You are not authorized to modify '{field}' on your own profile.")

        data = guard_account_changes(request.user, request.data, request.user)
        serializer = UserSerializer(request.user, data=data, partial=True)
        if serializer.is_valid():
            serializer.save()
            data = serializer.data
            data['effective_permissions'] = compute_effective_permissions(request.user)
            return Response(data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class ChangePasswordView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        new_password = request.data.get('newPassword') or request.data.get('new_password')
        if not new_password:
            return Response(
                {'error': 'New password is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        user = request.user
        user.set_password(new_password)
        user.force_password_change = False
        user.save(update_fields=['password', 'force_password_change'])
        return Response({'success': True, 'message': 'Password changed successfully'})


class EmployeeViewSet(viewsets.ModelViewSet):
    """
    Department-Wise Employee Management with Centralized Server-Side RBAC.
    Enforces scope isolation, prevents self-escalation, bounds admin privileges,
    and returns 401 unauthenticated / 403 unauthorized.
    """
    queryset = User.objects.all().order_by('-date_joined', '-id')
    serializer_class = UserSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        if not user or not user.is_authenticated:
            return User.objects.none()

        if is_super_admin(user):
            qs = User.objects.all()
        else:
            role_type = getattr(user, 'role_type', 'employee')
            data_scope = getattr(user, 'data_scope', 'own')

            if role_type == 'admin':
                if data_scope == 'all':
                    qs = User.objects.all()
                elif data_scope == 'department':
                    qs = User.objects.filter(department_id=user.department_id)
                else:
                    qs = User.objects.filter(id=user.id)
            elif role_type == 'department_manager':
                if user.department_id:
                    qs = User.objects.filter(department_id=user.department_id)
                else:
                    qs = User.objects.filter(id=user.id)
            elif data_scope == 'department' and user.department_id:
                qs = User.objects.filter(department_id=user.department_id)
            else:
                qs = User.objects.filter(id=user.id)

        # Support is_active / status filtering
        is_active_param = self.request.query_params.get('is_active')
        if is_active_param is not None:
            if is_active_param.lower() in ['true', '1']:
                qs = qs.filter(is_active=True, status='active')
            elif is_active_param.lower() in ['false', '0']:
                qs = qs.filter(Q(is_active=False) | Q(status='inactive'))

        status_param = self.request.query_params.get('status')
        if status_param and status_param != 'all':
            qs = qs.filter(status__iexact=status_param)

        if not (is_super_admin(user) and self.request.query_params.get('includeDeleted') in ('1', 'true')):
            qs = qs.filter(deleted_at__isnull=True)

        # the department of each person is shown: fetch it in the same query, not one query per person
        return qs.select_related('department', 'role_profile').order_by('-date_joined', '-id')

    @action(detail=False, methods=['get'])
    def directory(self, request):
        """Names to assign work to. Every signed-in user needs them, whatever their data scope, so only
        name, department, designation and whether any ERP access is set are given: no username, contact, salary
        or other personal data."""
        people = User.objects.filter(is_active=True, deleted_at__isnull=True).exclude(status__iexact='inactive')
        return Response([{
            'id': str(u.id), 'name': u.get_full_name() or u.get_username(),
            'first_name': u.first_name, 'last_name': u.last_name,
            'department_id': u.department_id or '', 'department_name': u.department_name or '',
            'department': u.department_name or '', 'designation': u.designation or '', 'status': 'active',
            'has_access': bool(is_super_admin(u) or (u.custom_permissions or {}).get('pages')),
        } for u in people.order_by('first_name', 'last_name')])

    def get_object(self):
        pk = self.kwargs.get('pk')
        target = User.objects.filter(
            Q(id=pk) | Q(username=pk) | Q(id__iexact=pk) | Q(username__iexact=pk)
        ).first()

        if not target and pk == 'EMP-001':
            target = User.objects.filter(username='admin').first()

        if not target:
            raise NotFound(f"Employee '{pk}' not found.")

        # Enforce scope permission check on target object
        user = self.request.user
        if not user or not user.is_authenticated:
            raise NotAuthenticated("Authentication credentials required.")

        if is_super_admin(user):
            return target

        if str(target.id) == str(user.id):
            return target

        role_type = getattr(user, 'role_type', 'employee')
        data_scope = getattr(user, 'data_scope', 'own')

        # Admin with all scope can access any employee
        if role_type == 'admin' and data_scope == 'all':
            return target

        # Admin or Manager within same department
        if role_type in ('admin', 'department_manager'):
            if user.department_id and target.department_id and str(user.department_id) == str(target.department_id):
                return target
            raise PermissionDenied("You are not permitted to access employee records outside your department.")

        # Employee with department scope
        if role_type == 'employee' and data_scope == 'department':
            if user.department_id and target.department_id and str(user.department_id) == str(target.department_id):
                return target
            raise PermissionDenied("You are not permitted to access employee records outside your department.")

        # Employee with own scope cannot access others
        raise PermissionDenied("You are not permitted to access other employees' records.")

    def _validate_foreign_keys(self, data):
        dept_id = data.get('department_id') or data.get('departmentId')
        if dept_id:
            dept_exists = Department.objects.filter(Q(id=dept_id) | Q(code__iexact=dept_id)).exists()
            if not dept_exists:
                raise ValidationError({'department_id': f"Department '{dept_id}' does not exist."})

        mgr_id = data.get('reporting_manager_id') or data.get('reportingManagerId')
        if mgr_id:
            mgr_exists = User.objects.filter(Q(id=mgr_id) | Q(username__iexact=mgr_id)).exists()
            if not mgr_exists:
                raise ValidationError({'reporting_manager_id': f"Reporting manager '{mgr_id}' does not exist."})

        role_id = data.get('role_id') or data.get('roleId')
        if role_id:
            role_exists = Role.objects.filter(id=role_id).exists()
            if not role_exists:
                raise ValidationError({'role_id': f"Role '{role_id}' does not exist."})

    def create(self, request, *args, **kwargs):
        if not is_admin(request.user):
            raise PermissionDenied("Only administrators can register new employees.")

        # Admin authority limit: Non-super-admin cannot create super_admin accounts
        req_role_type = request.data.get('role_type') or request.data.get('roleType')
        if req_role_type == 'super_admin' and not is_super_admin(request.user):
            raise PermissionDenied("Admins cannot create Super Admin accounts.")

        req_scope = request.data.get('data_scope') or request.data.get('dataScope')
        if req_scope == 'all' and not is_super_admin(request.user) and getattr(request.user, 'data_scope', '') != 'all':
            raise PermissionDenied("Admins cannot grant 'all' data scope beyond their own authority.")

        self._validate_foreign_keys(request.data)

        # Auto-seed new employee with department defaults if department provided
        data = guard_account_changes(request.user, request.data)
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        dept_id = data.get('department_id') or data.get('departmentId')
        if dept_id:
            dept = Department.objects.filter(Q(id=dept_id) | Q(code__iexact=dept_id)).first()
            if dept:
                if 'assigned_modules' not in data and 'assignedModules' not in data:
                    data['assigned_modules'] = dept.assigned_modules
                if 'custom_permissions' not in data and 'customPermissions' not in data:
                    data['custom_permissions'] = dept.default_permissions

        # Ensure unique ID to prevent multi-device collision (reject accidental DOC- temp IDs from client)
        emp_id = str(data.get('id') or data.get('employee_id') or data.get('employeeId') or '').strip()
        if not emp_id or emp_id.upper().startswith('DOC-') or User.objects.filter(id__iexact=emp_id).exists():
            existing_ids = User.objects.filter(id__startswith='EMP-').values_list('id', flat=True)
            max_num = 0
            for eid in existing_ids:
                try:
                    num = int(eid.replace('EMP-', ''))
                    if num > max_num:
                        max_num = num
                except (ValueError, TypeError):
                    pass
            data['id'] = f"EMP-{max_num + 1:03d}"

        from django.db import transaction
        with transaction.atomic():
            serializer = self.get_serializer(data=data)
            serializer.is_valid(raise_exception=True)
            user_obj = serializer.save()
            # Seed leave balances immediately for the new employee
            try:
                from apps.hr.views import _seed_leave_balances_for_employee
                _seed_leave_balances_for_employee(user_obj)
            except Exception:
                pass
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        target = self.get_object()

        # Rule: Employees cannot escalate or modify their own role, scope, or permissions
        if str(target.id) == str(request.user.id) and not is_super_admin(request.user):
            privileged_fields = [
                'role_type', 'roleType', 'data_scope', 'dataScope',
                'assigned_modules', 'assignedModules',
                'custom_permissions', 'customPermissions',
                'explicit_restrictions', 'explicitRestrictions',
                'can_assign_tasks', 'canAssignTasks',
                'can_approve_leaves', 'canApproveLeaves',
                'can_manage_attendance', 'canManageAttendance',
                'can_export_data', 'canExportData',
                'is_active', 'isActive',
            ]
            for pf in privileged_fields:
                if pf in request.data:
                    raise PermissionDenied("Employees are not permitted to change their own role, scope, or permissions.")

        # Rule: Only Super Admins can modify Super Admin accounts
        if target.role_type == 'super_admin' and not is_super_admin(request.user):
            raise PermissionDenied("Only Super Admins can modify Super Admin accounts.")

        # Rule: Admins cannot promote anyone to Super Admin
        req_role_type = request.data.get('role_type') or request.data.get('roleType')
        if req_role_type == 'super_admin' and not is_super_admin(request.user):
            raise PermissionDenied("Admins cannot grant Super Admin privileges.")

        # Rule: Admins cannot grant 'all' data scope if they do not possess it
        req_scope = request.data.get('data_scope') or request.data.get('dataScope')
        if req_scope == 'all' and not is_super_admin(request.user) and getattr(request.user, 'data_scope', '') != 'all':
            raise PermissionDenied("Admins cannot grant 'all' data scope beyond their own authority.")

        incoming = guard_account_changes(request.user, request.data, target)
        self._validate_foreign_keys(incoming)

        serializer = self.get_serializer(target, data=incoming, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        """Soft delete: the employee can no longer log in and disappears from lists, but the row (and every
        record that points to it) stays. Restore with POST employees/<id>/restore/."""
        if not is_super_admin(request.user):
            raise PermissionDenied("Employee deletion is restricted to Super Admins. Use deactivate instead.")
        target = self.get_object()
        if str(target.id) == str(request.user.id):
            return Response({'error': 'You cannot delete your own account.'}, status=status.HTTP_400_BAD_REQUEST)
        from django.utils import timezone
        target.is_active = False
        target.status = 'inactive'
        target.deleted_at = timezone.now()
        target.deleted_by = (getattr(request.user, 'name', '') or request.user.username)
        target.save(update_fields=['is_active', 'status', 'deleted_at', 'deleted_by'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'], url_path='restore')
    def restore(self, request, pk=None):
        if not is_super_admin(request.user):
            raise PermissionDenied("Only a Super Admin can restore a deleted employee.")
        target = self.get_object()
        if not target.deleted_at:
            return Response({'error': 'This employee is not deleted.'}, status=status.HTTP_400_BAD_REQUEST)
        target.is_active = True
        target.status = 'active'
        target.deleted_at = None
        target.deleted_by = ''
        target.save(update_fields=['is_active', 'status', 'deleted_at', 'deleted_by'])
        return Response({'success': True, 'id': target.id, 'message': 'Employee restored.'})

    @action(detail=True, methods=['post'], url_path='reset-password')
    def reset_password(self, request, pk=None):
        target = self.get_object()

        if not is_admin(request.user) and str(target.id) != str(request.user.id):
            raise PermissionDenied("Only administrators or the account holder can reset passwords.")

        new_password = (
            request.data.get('password') or
            request.data.get('new_password') or
            request.data.get('newPassword') or
            'password123'
        )
        target.set_password(new_password)
        target.force_password_change = True
        target.save(update_fields=['password', 'force_password_change'])
        return Response({
            'success': True,
            'message': f"Password for {target.username} has been reset successfully.",
            'username': target.username
        })

    @action(detail=True, methods=['get', 'patch', 'post'], url_path='permissions')
    def manage_permissions(self, request, pk=None):
        target = self.get_object()

        if request.method == 'GET':
            return Response({
                'id': target.id,
                'name': target.name,
                'username': target.username,
                'department_id': target.department_id,
                'department_name': target.department_name,
                'role_type': target.role_type,
                'data_scope': target.data_scope,
                'assigned_modules': target.assigned_modules,
                'custom_permissions': target.custom_permissions,
                'explicit_restrictions': target.explicit_restrictions,
                'permissions_review_required': target.permissions_review_required,
                'previous_department_name': target.previous_department_name,
                'can_assign_tasks': target.can_assign_tasks,
                'can_approve_leaves': target.can_approve_leaves,
                'can_manage_attendance': target.can_manage_attendance,
                'can_export_data': target.can_export_data,
                'effective_permissions': compute_effective_permissions(target),
            })

        # Modifications require Admin privileges
        if not is_admin(request.user):
            raise PermissionDenied("Admin privileges required to manage employee permissions.")

        # Self-escalation prevention
        if str(target.id) == str(request.user.id) and not is_super_admin(request.user):
            raise PermissionDenied("Employees and Admins cannot modify their own permissions.")

        data = request.data

        # Authority limit checks for non-super-admins
        if not is_super_admin(request.user):
            if data.get('role_type') == 'super_admin':
                raise PermissionDenied("Admins cannot grant Super Admin role.")
            if data.get('data_scope') == 'all' and getattr(request.user, 'data_scope', '') != 'all':
                raise PermissionDenied("Admins cannot grant 'all' data scope beyond their own authority.")

        if 'role_type' in data:
            target.role_type = data['role_type']
        if 'data_scope' in data:
            target.data_scope = data['data_scope']
        if 'assigned_modules' in data:
            target.assigned_modules = data['assigned_modules']
        if 'custom_permissions' in data:
            target.custom_permissions = data['custom_permissions']
        if 'explicit_restrictions' in data:
            target.explicit_restrictions = data['explicit_restrictions']
        if 'permissions_review_required' in data:
            target.permissions_review_required = bool(data['permissions_review_required'])
        if 'can_assign_tasks' in data:
            target.can_assign_tasks = bool(data['can_assign_tasks'])
        if 'can_approve_leaves' in data:
            target.can_approve_leaves = bool(data['can_approve_leaves'])
        if 'can_manage_attendance' in data:
            target.can_manage_attendance = bool(data['can_manage_attendance'])
        if 'can_export_data' in data:
            target.can_export_data = bool(data['can_export_data'])

        target.save()

        # Audit log entry
        try:
            from apps.core.models import AuditLog
            admin_name = getattr(request.user, 'name', request.user.username)
            AuditLog.objects.create(
                user_id=request.user.id,
                user_name=admin_name,
                role=getattr(request.user, 'role_type', 'admin'),
                department=getattr(request.user, 'department_name', 'Management'),
                action='UPDATE',
                module='Access Control & Security',
                page='Manage Employee Permissions',
                record_id=target.id,
                notes=f"Updated permissions and scope for employee {target.name} ({target.id})",
            )
        except Exception:
            pass

        return Response({
            'success': True,
            'message': f"Permissions updated successfully for {target.name}",
            'user': UserSerializer(target).data,
            'effective_permissions': compute_effective_permissions(target),
        })

    @action(detail=True, methods=['get'], url_path='effective-permissions')
    def effective_permissions(self, request, pk=None):
        target = self.get_object()
        return Response(compute_effective_permissions(target))

    @action(detail=True, methods=['post'], url_path='deactivate')
    def deactivate(self, request, pk=None):
        if not is_admin(request.user):
            raise PermissionDenied("Only administrators can deactivate employee accounts.")

        target = self.get_object()

        if str(target.id) == str(request.user.id):
            return Response(
                {'error': 'You cannot deactivate your own account.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if target.role_type == 'super_admin' and not is_super_admin(request.user):
            raise PermissionDenied("Only Super Admins can deactivate Super Admin accounts.")

        target.is_active = False
        target.status = 'inactive'
        target.save(update_fields=['is_active', 'status'])

        try:
            from apps.core.models import AuditLog
            admin_name = getattr(request.user, 'name', request.user.username)
            AuditLog.objects.create(
                user_id=request.user.id,
                user_name=admin_name,
                role=getattr(request.user, 'role_type', 'admin'),
                department=getattr(request.user, 'department_name', 'Management'),
                action='DEACTIVATE',
                module='Access Control & Security',
                page='Employee Accounts',
                record_id=target.id,
                notes=f"Deactivated employee account {target.name} ({target.id})",
            )
        except Exception:
            pass

        return Response({
            'success': True,
            'message': f"Employee account {target.name} has been deactivated.",
            'user': UserSerializer(target).data
        })

    @action(detail=True, methods=['post'], url_path='activate')
    def activate(self, request, pk=None):
        if not is_admin(request.user):
            raise PermissionDenied("Only administrators can activate employee accounts.")

        target = self.get_object()
        target.is_active = True
        target.status = 'active'
        target.save(update_fields=['is_active', 'status'])

        return Response({
            'success': True,
            'message': f"Employee account {target.name} has been activated.",
            'user': UserSerializer(target).data
        })
