import uuid
from django.contrib.auth.models import AbstractUser
from django.db import models


def generate_user_id():
    return f"USR-{uuid.uuid4().hex[:12].upper()}"


class User(AbstractUser):
    id = models.CharField(max_length=64, primary_key=True, default=generate_user_id)
    gender = models.CharField(max_length=20, default='male')
    dob = models.CharField(max_length=30, blank=True, default='')
    mobile = models.CharField(max_length=30, blank=True, default='')
    phone = models.CharField(max_length=30, blank=True, default='')
    address = models.TextField(blank=True, default='')
    department = models.ForeignKey(
        'organization.Department',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='employees'
    )
    department_name = models.CharField(max_length=100, blank=True, default='')
    designation = models.CharField(max_length=100, blank=True, default='')
    role_profile = models.ForeignKey(
        'organization.Role',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='users'
    )
    role_name = models.CharField(max_length=100, blank=True, default='')
    reporting_manager_id = models.CharField(max_length=64, blank=True, null=True)
    reporting_manager_name = models.CharField(max_length=150, blank=True, null=True)
    # who approves this employee's requests (Approval Setup page); blank = the module's department rules
    approver_id = models.CharField(max_length=64, blank=True, default='')
    joining_date = models.CharField(max_length=30, blank=True, default='')
    employment_type = models.CharField(max_length=50, default='full_time')
    status = models.CharField(max_length=30, default='active')
    role_type = models.CharField(
        max_length=30,
        default='employee',
        choices=[
            ('super_admin', 'Super Admin'),
            ('admin', 'Admin'),
            ('department_manager', 'Department Manager'),
            ('employee', 'Department Employee'),
        ]
    )
    data_scope = models.CharField(
        max_length=30,
        default='own',
        choices=[
            ('own', 'Own Records'),
            ('assigned', 'Assigned Records'),
            ('department', 'Department Records'),
            ('all', 'All Company Records'),
        ]
    )
    assigned_modules = models.JSONField(default=list, blank=True)
    custom_permissions = models.JSONField(default=dict, blank=True)
    can_assign_tasks = models.BooleanField(default=False)
    can_approve_leaves = models.BooleanField(default=False)
    can_manage_attendance = models.BooleanField(default=False)
    can_export_data = models.BooleanField(default=False)
    force_password_change = models.BooleanField(default=False)
    work_location = models.CharField(max_length=150, default='Makarpura Plant, Vadodara', blank=True)
    emergency_contact = models.CharField(max_length=100, blank=True, default='')
    last_login_str = models.CharField(max_length=60, blank=True, default='')
    is_family_member = models.BooleanField(default=False)
    # Listed on Users & Employees: people who actually use the ERP with their own login
    erp_login = models.BooleanField(default=False)
    profile_photo = models.CharField(max_length=255, blank=True, default='')
    bank_name = models.CharField(max_length=150, blank=True, default='')
    bank_account_no = models.CharField(max_length=50, blank=True, default='')
    bank_account_name = models.CharField(max_length=150, blank=True, default='')
    bank_ifsc = models.CharField(max_length=30, blank=True, default='')
    bank_branch = models.CharField(max_length=150, blank=True, default='')
    explicit_restrictions = models.JSONField(default=list, blank=True)
    permissions_review_required = models.BooleanField(default=False)
    previous_department_name = models.CharField(max_length=100, blank=True, default='')
    # employee 'delete' is soft: is_active=False plus who/when (a deactivated employee has no deleted_at)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.CharField(max_length=150, blank=True, default='')

    def save(self, *args, **kwargs):
        if not self.id:
            self.id = generate_user_id()

        # Check if existing user and department changed
        if self.pk:
            try:
                old = User.objects.filter(pk=self.pk).values('department_id', 'department_name').first()
                if old and old['department_id'] and self.department_id and old['department_id'] != self.department_id:
                    self.permissions_review_required = True
                    self.previous_department_name = old['department_name'] or ''
                    # Page-level access (custom_permissions['pages']) is set explicitly by an admin
                    # in the employee form, so a department change must not wipe it.
                    page_level = isinstance(self.custom_permissions, dict) and isinstance(self.custom_permissions.get('pages'), dict)
                    if not page_level:
                        # Reset department-specific permissions so permissions from old department are not retained silently
                        if self.department and getattr(self.department, 'assigned_modules', None):
                            self.assigned_modules = list(self.department.assigned_modules)
                        if self.department and getattr(self.department, 'default_permissions', None):
                            self.custom_permissions = dict(self.department.default_permissions)
                        else:
                            self.custom_permissions = {}
            except Exception:
                pass

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.id})"

    @property
    def name(self):
        return f"{self.first_name} {self.last_name}".strip()
