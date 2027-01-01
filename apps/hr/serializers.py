from rest_framework import serializers
from .models import (
    Designation, EmployeeDocument, ShiftMaster, AttendanceRecord,
    LeaveType, LeaveBalance, LeaveRequest, WFHRequest, MissedPunchRequest, AttendanceRegularization,
    OvertimeRecord, EarlyCheckoutRequest, SalaryComponent, SalaryStructure,
    PayrollRecord, EmployeeAdvanceLoan, ReimbursementExpense,
    EmployeeOnboarding, EmployeeTransfer, EmployeePromotion, EmployeeExit,
    Holiday, EmployeeAppraisal, PunchMachineConfig, PunchLog,
    BiometricEmployeeMapping
)


class UniqueTogetherCheckMixin:
    """These serializers declare each column twice (camelCase and snake_case), which makes REST framework's own
    unique-together validator crash with a server error on every save. The same rule is checked here instead."""

    def get_unique_together_validators(self):
        return []

    def validate(self, attrs):
        attrs = super().validate(attrs)
        model = self.Meta.model
        for names in model._meta.unique_together:
            values = {n: attrs[n] if n in attrs else getattr(self.instance, n, None) for n in names}
            if any(v is None or v == '' for v in values.values()):
                continue
            clash = model._default_manager.filter(**values)
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                what = ', '.join(f"{n.replace('_', ' ')} {v}" for n, v in values.items())
                raise serializers.ValidationError({'non_field_errors': [f"A record already exists for {what}."]})
        return attrs


class DesignationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Designation
        fields = '__all__'

    def validate_designation_name(self, value):
        if not value or not str(value).strip():
            raise serializers.ValidationError("Designation title cannot be blank.")
        if len(str(value).strip()) < 2:
            raise serializers.ValidationError("Designation title must be at least 2 characters.")
        return str(value).strip()

    def validate_department(self, value):
        if not value or not str(value).strip():
            raise serializers.ValidationError("Department is required.")
        return str(value).strip()


class EmployeeDocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeDocument
        fields = '__all__'

    def validate_document_number(self, value):
        if not value or not str(value).strip():
            raise serializers.ValidationError("Document number cannot be blank.")
        return str(value).strip().replace(' ', '')


class ShiftMasterSerializer(serializers.ModelSerializer):
    shiftName = serializers.CharField(source='shift_name', required=False)
    startTime = serializers.CharField(source='start_time', required=False)
    endTime = serializers.CharField(source='end_time', required=False)
    gracePeriodMinutes = serializers.IntegerField(source='grace_period_minutes', required=False)
    breakDurationMinutes = serializers.IntegerField(source='break_duration_minutes', required=False)
    lateRule = serializers.CharField(source='late_rule', required=False, allow_blank=True)
    earlyCheckoutRule = serializers.CharField(source='early_checkout_rule', required=False, allow_blank=True)
    overtimeRule = serializers.CharField(source='overtime_rule', required=False, allow_blank=True)
    weeklyOff = serializers.CharField(source='weekly_off', required=False, allow_blank=True)

    class Meta:
        model = ShiftMaster
        fields = '__all__'

    def validate(self, data):
        shift_name = data.get('shift_name', '')
        if not shift_name and not self.instance:
            raise serializers.ValidationError({"shift_name": "Please enter the shift name."})

        if shift_name:
            qs = ShiftMaster.objects.filter(shift_name__iexact=shift_name.strip())
            if self.instance:
                qs = qs.exclude(id=self.instance.id)
            if qs.exists():
                raise serializers.ValidationError({"shift_name": "A shift with this name already exists."})

        start_time = data.get('start_time', '')
        if not start_time and not self.instance:
            raise serializers.ValidationError({"start_time": "Please select the start time."})

        end_time = data.get('end_time', '')
        if not end_time and not self.instance:
            raise serializers.ValidationError({"end_time": "Please select the end time."})

        return data


class AttendanceRecordSerializer(UniqueTogetherCheckMixin, serializers.ModelSerializer):
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    shiftName = serializers.CharField(source='shift_name', required=False, allow_blank=True)
    checkIn = serializers.CharField(source='check_in', required=False, allow_blank=True)
    checkOut = serializers.CharField(source='check_out', required=False, allow_blank=True)
    firstIn = serializers.CharField(source='first_in', required=False, allow_blank=True)
    lastOut = serializers.CharField(source='last_out', required=False, allow_blank=True)
    punchCount = serializers.IntegerField(source='punch_count', required=False)
    totalHours = serializers.DecimalField(source='total_hours', max_digits=5, decimal_places=2, required=False)
    lateMinutes = serializers.IntegerField(source='late_minutes', required=False)
    earlyCheckoutMinutes = serializers.IntegerField(source='early_checkout_minutes', required=False)
    overtimeHours = serializers.DecimalField(source='overtime_hours', max_digits=5, decimal_places=2, required=False)
    isManuallyApproved = serializers.BooleanField(source='is_manually_approved', required=False)
    isMissingPunch = serializers.BooleanField(source='is_missing_punch', required=False)

    class Meta:
        model = AttendanceRecord
        fields = '__all__'

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        for camel, snake in [
            ('employeeId', 'employee_id'),
            ('employeeName', 'employee_name'),
            ('shiftName', 'shift_name'),
            ('checkIn', 'check_in'),
            ('checkOut', 'check_out'),
            ('firstIn', 'first_in'),
            ('lastOut', 'last_out'),
            ('punchCount', 'punch_count'),
            ('totalHours', 'total_hours'),
            ('lateMinutes', 'late_minutes'),
            ('earlyCheckoutMinutes', 'early_checkout_minutes'),
            ('overtimeHours', 'overtime_hours'),
            ('isManuallyApproved', 'is_manually_approved'),
            ('isMissingPunch', 'is_missing_punch'),
        ]:
            if camel in data:
                ret[snake] = data[camel]
        return ret


class LeaveTypeSerializer(serializers.ModelSerializer):
    leaveCode = serializers.CharField(source='leave_code', required=False)
    leaveName = serializers.CharField(source='leave_name', required=False)
    annualQuota = serializers.DecimalField(source='annual_quota', max_digits=5, decimal_places=1, required=False)
    monthlyAccrual = serializers.DecimalField(source='monthly_accrual', max_digits=5, decimal_places=2, required=False)
    carryForwardAllowed = serializers.BooleanField(source='carry_forward_allowed', required=False)
    maxConsecutiveDays = serializers.IntegerField(source='max_consecutive_days', required=False)
    halfDayAllowed = serializers.BooleanField(source='half_day_allowed', required=False)
    attachmentRequired = serializers.BooleanField(source='attachment_required', required=False)

    class Meta:
        model = LeaveType
        fields = '__all__'

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        for camel, snake in [
            ('leaveCode', 'leave_code'),
            ('leaveName', 'leave_name'),
            ('annualQuota', 'annual_quota'),
            ('monthlyAccrual', 'monthly_accrual'),
            ('carryForwardAllowed', 'carry_forward_allowed'),
            ('maxConsecutiveDays', 'max_consecutive_days'),
            ('halfDayAllowed', 'half_day_allowed'),
            ('attachmentRequired', 'attachment_required'),
        ]:
            if camel in data:
                ret[snake] = data[camel]
        return ret


class LeaveBalanceSerializer(UniqueTogetherCheckMixin, serializers.ModelSerializer):
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    leaveTypeId = serializers.CharField(source='leave_type_id', required=False)
    leaveCode = serializers.CharField(source='leave_code', required=False)
    leaveName = serializers.CharField(source='leave_name', required=False)
    financialYear = serializers.CharField(source='financial_year', required=False)
    totalCredited = serializers.DecimalField(source='total_credited', max_digits=5, decimal_places=1, required=False)
    pendingApproval = serializers.DecimalField(source='pending_approval', max_digits=5, decimal_places=1, required=False)
    availableBalance = serializers.DecimalField(source='available_balance', max_digits=5, decimal_places=1, required=False)
    updatedAt = serializers.DateTimeField(source='updated_at', required=False)

    class Meta:
        model = LeaveBalance
        fields = '__all__'
        validators = []  # camelCase duplicates of the unique_together fields break DRF's auto validator (500)

    def validate(self, attrs):
        qs = LeaveBalance.objects.filter(employee_id=attrs.get('employee_id', getattr(self.instance, 'employee_id', None)),
                                         leave_type_id=attrs.get('leave_type_id', getattr(self.instance, 'leave_type_id', None)),
                                         financial_year=attrs.get('financial_year', getattr(self.instance, 'financial_year', '2026-2027')))
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('A leave balance for this employee, leave type and year already exists.')
        return attrs

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        for camel, snake in [
            ('employeeId', 'employee_id'),
            ('employeeName', 'employee_name'),
            ('leaveTypeId', 'leave_type_id'),
            ('leaveCode', 'leave_code'),
            ('leaveName', 'leave_name'),
            ('financialYear', 'financial_year'),
            ('totalCredited', 'total_credited'),
            ('pendingApproval', 'pending_approval'),
            ('availableBalance', 'available_balance'),
        ]:
            if camel in data:
                ret[snake] = data[camel]
        return ret


class LeaveRequestSerializer(serializers.ModelSerializer):
    leaveNumber = serializers.CharField(source='leave_number', required=False)
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    leaveTypeId = serializers.CharField(source='leave_type_id', required=False, allow_blank=True)
    leaveName = serializers.CharField(source='leave_name', required=False)
    fromDate = serializers.DateField(source='from_date', required=False)
    toDate = serializers.DateField(source='to_date', required=False)
    numberOfDays = serializers.DecimalField(source='number_of_days', max_digits=5, decimal_places=1, required=False, default=1.0)
    isHalfDay = serializers.BooleanField(source='is_half_day', required=False, default=False)
    attachmentUrl = serializers.CharField(source='attachment_url', required=False, allow_blank=True)
    reportingManager = serializers.CharField(source='reporting_manager', required=False, allow_blank=True)
    appliedDate = serializers.DateField(source='applied_date', required=False)
    approvedBy = serializers.CharField(source='approved_by', required=False, allow_blank=True)
    approvedDate = serializers.DateField(source='approved_date', required=False, allow_null=True)
    managerRemarks = serializers.CharField(source='manager_remarks', required=False, allow_blank=True)
    adminRemarks = serializers.CharField(source='admin_remarks', required=False, allow_blank=True)

    class Meta:
        model = LeaveRequest
        fields = '__all__'
        read_only_fields = ['id', 'leave_number', 'applied_date']
        extra_kwargs = {
            'id': {'required': False, 'read_only': True},
            'leave_number': {'required': False, 'read_only': True},
            'applied_date': {'required': False, 'read_only': True},
            'department': {'required': False},
            'reason': {'required': False},
            'from_date': {'required': False},
            'to_date': {'required': False},
            'number_of_days': {'required': False},
            'employee_id': {'required': False},
            'employee_name': {'required': False},
            'leave_name': {'required': False},
        }

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        for camel, snake in [
            ('leaveNumber', 'leave_number'),
            ('employeeId', 'employee_id'),
            ('employeeName', 'employee_name'),
            ('leaveTypeId', 'leave_type_id'),
            ('leaveName', 'leave_name'),
            ('fromDate', 'from_date'),
            ('toDate', 'to_date'),
            ('numberOfDays', 'number_of_days'),
            ('isHalfDay', 'is_half_day'),
            ('attachmentUrl', 'attachment_url'),
            ('reportingManager', 'reporting_manager'),
            ('appliedDate', 'applied_date'),
            ('managerRemarks', 'manager_remarks'),
            ('adminRemarks', 'admin_remarks'),
        ]:
            if camel in data and snake not in data:
                data[snake] = data[camel]
        return super().to_internal_value(data)

    def validate(self, data):
        if not data.get('employee_id') and not self.instance:
            raise serializers.ValidationError({"employee_id": "Please select the employee."})

        if not data.get('leave_name') and not data.get('leave_type_id') and not self.instance:
            raise serializers.ValidationError({"leave_type_id": "Please select the leave type."})

        from_date = data.get('from_date')
        if not from_date and not self.instance:
            raise serializers.ValidationError({"from_date": "Please select the start date."})

        to_date = data.get('to_date')
        if not to_date and not self.instance:
            raise serializers.ValidationError({"to_date": "Please select the end date."})

        if from_date and to_date and to_date < from_date:
            raise serializers.ValidationError({"to_date": "The end date cannot be earlier than the start date."})

        reason = (data.get('reason') or '').strip()
        if not reason and not self.instance:
            raise serializers.ValidationError({"reason": "Please enter the reason for leave."})

        return data


class WFHRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = WFHRequest
        fields = '__all__'


class MissedPunchRequestSerializer(serializers.ModelSerializer):
    requestNumber = serializers.CharField(source='request_number', required=False)
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    missingPunchType = serializers.CharField(source='missing_punch_type', required=False)
    requestedTime = serializers.CharField(source='requested_time', required=False)
    reportingManager = serializers.CharField(source='reporting_manager', required=False, allow_blank=True)

    class Meta:
        model = MissedPunchRequest
        fields = '__all__'

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        if 'id' in data:
            ret['id'] = data['id']
        if 'requestNumber' in data and 'request_number' not in ret:
            ret['request_number'] = data['requestNumber']
        if 'employeeId' in data and 'employee_id' not in ret:
            ret['employee_id'] = data['employeeId']
        if 'employeeName' in data and 'employee_name' not in ret:
            ret['employee_name'] = data['employeeName']
        if 'missingPunchType' in data and 'missing_punch_type' not in ret:
            ret['missing_punch_type'] = data['missingPunchType']
        if 'requestedTime' in data and 'requested_time' not in ret:
            ret['requested_time'] = data['requestedTime']
        if 'reportingManager' in data and 'reporting_manager' not in ret:
            ret['reporting_manager'] = data['reportingManager']
        return ret



class AttendanceRegularizationSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttendanceRegularization
        fields = '__all__'


class OvertimeRecordSerializer(serializers.ModelSerializer):
    overtimeNo = serializers.CharField(source='overtime_no', required=False)
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    regularHours = serializers.DecimalField(source='regular_hours', max_digits=5, decimal_places=2, required=False)
    overtimeHours = serializers.DecimalField(source='overtime_hours', max_digits=5, decimal_places=2, required=False)
    overtimeRateMultiplier = serializers.DecimalField(source='overtime_rate_multiplier', max_digits=4, decimal_places=2, required=False)
    overtimeAmount = serializers.DecimalField(source='overtime_amount', max_digits=10, decimal_places=2, required=False)
    approvedBy = serializers.CharField(source='approved_by', required=False, allow_blank=True)

    class Meta:
        model = OvertimeRecord
        fields = '__all__'

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        if 'id' in data:
            ret['id'] = data['id']
        if 'overtimeNo' in data and 'overtime_no' not in ret:
            ret['overtime_no'] = data['overtimeNo']
        if 'employeeId' in data and 'employee_id' not in ret:
            ret['employee_id'] = data['employeeId']
        if 'employeeName' in data and 'employee_name' not in ret:
            ret['employee_name'] = data['employeeName']
        if 'regularHours' in data and 'regular_hours' not in ret:
            ret['regular_hours'] = data['regularHours']
        if 'overtimeHours' in data and 'overtime_hours' not in ret:
            ret['overtime_hours'] = data['overtimeHours']
        if 'overtimeRateMultiplier' in data and 'overtime_rate_multiplier' not in ret:
            ret['overtime_rate_multiplier'] = data['overtimeRateMultiplier']
        if 'overtimeAmount' in data and 'overtime_amount' not in ret:
            ret['overtime_amount'] = data['overtimeAmount']
        if 'approvedBy' in data and 'approved_by' not in ret:
            ret['approved_by'] = data['approvedBy']
        return ret



class EarlyCheckoutRequestSerializer(serializers.ModelSerializer):
    requestNumber = serializers.CharField(source='request_number', required=False)
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    shiftName = serializers.CharField(source='shift_name', required=False, allow_blank=True)
    expectedCheckout = serializers.CharField(source='expected_checkout', required=False, allow_blank=True)
    requestedCheckout = serializers.CharField(source='requested_checkout', required=False, allow_blank=True)

    class Meta:
        model = EarlyCheckoutRequest
        fields = '__all__'

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        if 'id' in data:
            ret['id'] = data['id']
        if 'requestNumber' in data and 'request_number' not in ret:
            ret['request_number'] = data['requestNumber']
        if 'employeeId' in data and 'employee_id' not in ret:
            ret['employee_id'] = data['employeeId']
        if 'employeeName' in data and 'employee_name' not in ret:
            ret['employee_name'] = data['employeeName']
        if 'shiftName' in data and 'shift_name' not in ret:
            ret['shift_name'] = data['shiftName']
        if 'expectedCheckout' in data and 'expected_checkout' not in ret:
            ret['expected_checkout'] = data['expectedCheckout']
        if 'requestedCheckout' in data and 'requested_checkout' not in ret:
            ret['requested_checkout'] = data['requestedCheckout']
        return ret


class SalaryComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = SalaryComponent
        fields = '__all__'


class SalaryStructureSerializer(serializers.ModelSerializer):
    class Meta:
        model = SalaryStructure
        fields = '__all__'


class PayrollRecordSerializer(serializers.ModelSerializer):
    makerName = serializers.SerializerMethodField()
    approverName = serializers.SerializerMethodField()
    paymentVoucherRef = serializers.SerializerMethodField()

    class Meta:
        model = PayrollRecord
        fields = '__all__'

    def get_makerName(self, obj):
        for n in (obj.calc_notes or []):
            if isinstance(n, str) and n.startswith('Calculated by:'):
                return n.split(':', 1)[1].strip()
        return ''

    def get_approverName(self, obj):
        try:
            from apps.core.approval_routes import approver_of, find_user, full_name
            ap = approver_of(find_user(obj.employee_id))
            if ap:
                return full_name(ap)
        except Exception:
            pass
        return ''

    def get_paymentVoucherRef(self, obj):
        if obj.status != 'Paid' and obj.payment_status != 'Paid':
            return ''
        try:
            from apps.accounting.ledger_models import Voucher
            vno = f'SALPAY-{obj.payroll_number}'
            return vno if Voucher.objects.filter(voucher_no=vno).exists() else ''
        except Exception:
            return ''


class EmployeeAdvanceLoanSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeAdvanceLoan
        fields = '__all__'


class ReimbursementExpenseSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReimbursementExpense
        fields = '__all__'


class EmployeeOnboardingSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeOnboarding
        fields = '__all__'


class EmployeeTransferSerializer(serializers.ModelSerializer):
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    effectiveDate = serializers.DateField(source='effective_date', required=False)
    fromDepartment = serializers.CharField(source='from_department', required=False, allow_blank=True)
    toDepartment = serializers.CharField(source='to_department', required=False)
    fromDesignation = serializers.CharField(source='from_designation', required=False, allow_blank=True)
    toDesignation = serializers.CharField(source='to_designation', required=False, allow_blank=True)
    fromLocation = serializers.CharField(source='from_location', required=False, allow_blank=True)
    toLocation = serializers.CharField(source='to_location', required=False, allow_blank=True)
    approvedBy = serializers.CharField(source='approved_by', required=False, allow_blank=True)

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        if 'id' in data:
            ret['id'] = data['id']
        if 'employeeId' in data and 'employee_id' not in ret:
            ret['employee_id'] = data['employeeId']
        if 'employeeName' in data and 'employee_name' not in ret:
            ret['employee_name'] = data['employeeName']
        if 'effectiveDate' in data and 'effective_date' not in ret:
            ret['effective_date'] = data['effectiveDate']
        if 'fromDepartment' in data and 'from_department' not in ret:
            ret['from_department'] = data['fromDepartment']
        if 'toDepartment' in data and 'to_department' not in ret:
            ret['to_department'] = data['toDepartment']
        if 'fromDesignation' in data and 'from_designation' not in ret:
            ret['from_designation'] = data['fromDesignation']
        if 'toDesignation' in data and 'to_designation' not in ret:
            ret['to_designation'] = data['toDesignation']
        if 'fromLocation' in data and 'from_location' not in ret:
            ret['from_location'] = data['fromLocation']
        if 'toLocation' in data and 'to_location' not in ret:
            ret['to_location'] = data['toLocation']
        if 'approvedBy' in data and 'approved_by' not in ret:
            ret['approved_by'] = data['approvedBy']
        return ret

    class Meta:
        model = EmployeeTransfer
        fields = '__all__'

    def validate(self, data):
        employee_id = data.get('employee_id')
        if not employee_id and not self.instance:
            raise serializers.ValidationError({"employee_id": "Please select the employee."})
        
        from_dept = data.get('from_department', '') or ''
        to_dept = data.get('to_department', '') or ''
        
        if not to_dept and not self.instance:
            raise serializers.ValidationError({"to_department": "Please select the new department."})
        
        if to_dept and from_dept and to_dept.strip().lower() == from_dept.strip().lower():
            raise serializers.ValidationError({"to_department": "The new department cannot be the same as the current department."})
        
        to_desg = data.get('to_designation', '') or ''
        if not to_desg and not self.instance:
            raise serializers.ValidationError({"to_designation": "Please select the new designation."})

        effective_date = data.get('effective_date')
        if not effective_date and not self.instance:
            raise serializers.ValidationError({"effective_date": "Please select the transfer effective date."})
        elif effective_date:
            from datetime import date
            if effective_date < date.today():
                raise serializers.ValidationError({"effective_date": "The transfer effective date cannot be in the past."})

        reason = data.get('reason', '') or ''
        if not reason and not self.instance:
            raise serializers.ValidationError({"reason": "Please enter the transfer reason."})

        return data


class EmployeePromotionSerializer(serializers.ModelSerializer):
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    effectiveDate = serializers.DateField(source='effective_date', required=False)
    oldDesignation = serializers.CharField(source='old_designation', required=False, allow_blank=True)
    newDesignation = serializers.CharField(source='new_designation', required=False)
    oldGrade = serializers.CharField(source='old_grade', required=False, allow_blank=True)
    newGrade = serializers.CharField(source='new_grade', required=False, allow_blank=True)
    oldCTC = serializers.DecimalField(source='old_ctc', max_digits=14, decimal_places=2, required=False)
    newCTC = serializers.DecimalField(source='new_ctc', max_digits=14, decimal_places=2, required=False)
    incrementPercentage = serializers.DecimalField(source='increment_percentage', max_digits=6, decimal_places=2, required=False)
    approvedBy = serializers.CharField(source='approved_by', required=False, allow_blank=True)

    class Meta:
        model = EmployeePromotion
        fields = '__all__'

    def validate(self, data):
        employee_id = data.get('employee_id')
        if not employee_id and not self.instance:
            raise serializers.ValidationError({"employee_id": "Please select the employee."})
        
        effective_date = data.get('effective_date')
        if not effective_date and not self.instance:
            raise serializers.ValidationError({"effective_date": "Please select the effective date."})

        new_ctc = data.get('new_ctc')
        if new_ctc is not None and new_ctc <= 0:
            raise serializers.ValidationError({"new_ctc": "Please enter the increment amount. Amount must be greater than zero."})

        return data


class EmployeeExitSerializer(serializers.ModelSerializer):
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    resignationDate = serializers.DateField(source='resignation_date', required=False)
    lastWorkingDate = serializers.DateField(source='last_working_date', required=False)
    noticePeriodDays = serializers.IntegerField(source='notice_period_days', required=False)
    exitInterviewNotes = serializers.CharField(source='exit_interview_notes', required=False, allow_blank=True)
    departmentClearance = serializers.BooleanField(source='department_clearance', required=False)
    assetReturnClearance = serializers.BooleanField(source='asset_return_clearance', required=False)
    hrClearance = serializers.BooleanField(source='hr_clearance', required=False)
    accountsClearance = serializers.BooleanField(source='accounts_clearance', required=False)

    class Meta:
        model = EmployeeExit
        fields = '__all__'

    def validate(self, data):
        employee_id = data.get('employee_id')
        if not employee_id and not self.instance:
            raise serializers.ValidationError({"employee_id": "Please select the employee."})
        
        res_date = data.get('resignation_date')
        if not res_date and not self.instance:
            raise serializers.ValidationError({"resignation_date": "Please select the resignation date."})

        lwd = data.get('last_working_date')
        if not lwd and not self.instance:
            raise serializers.ValidationError({"last_working_date": "Please select the last working day."})

        if res_date and lwd and lwd < res_date:
            raise serializers.ValidationError({"last_working_date": "The last working day cannot be earlier than the resignation date."})

        reason = data.get('reason', '')
        if not reason and not self.instance:
            raise serializers.ValidationError({"reason": "Please enter the reason for leaving."})

        return data


class HolidaySerializer(serializers.ModelSerializer):
    holidayName = serializers.CharField(source='holiday_name', required=False)
    holidayDate = serializers.DateField(source='holiday_date', required=False)
    holidayType = serializers.CharField(source='holiday_type', required=False, default='Public Holiday')
    applicableDepartments = serializers.JSONField(source='applicable_departments', required=False)
    isOptional = serializers.BooleanField(source='is_optional', required=False, default=False)
    financialYear = serializers.CharField(source='financial_year', required=False, default='FY 2026-27')

    class Meta:
        model = Holiday
        fields = '__all__'

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        if 'holidayName' in data:
            ret['holiday_name'] = data['holidayName']
        if 'holidayDate' in data:
            ret['holiday_date'] = data['holidayDate']
        if 'holidayType' in data:
            ret['holiday_type'] = data['holidayType']
        if 'applicableDepartments' in data:
            ret['applicable_departments'] = data['applicableDepartments']
        if 'isOptional' in data:
            ret['is_optional'] = data['isOptional']
        if 'financialYear' in data:
            ret['financial_year'] = data['financialYear']
        return ret

    def validate(self, data):
        holiday_name = (data.get('holiday_name') or '').strip()
        if not holiday_name and not self.instance:
            raise serializers.ValidationError({"holiday_name": "Please enter the holiday name."})

        holiday_date = data.get('holiday_date')
        if not holiday_date and not self.instance:
            raise serializers.ValidationError({"holiday_date": "Please select the holiday date."})

        # Check duplicate holiday on the same date
        if holiday_date:
            qs = Holiday.objects.filter(holiday_date=holiday_date)
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError({"holiday_date": "A holiday already exists on this date."})

        return data


class EmployeeAppraisalSerializer(serializers.ModelSerializer):
    appraisalNumber = serializers.CharField(source='appraisal_number', required=False)
    employeeId = serializers.CharField(source='employee_id', required=False)
    employeeName = serializers.CharField(source='employee_name', required=False)
    cyclePeriod = serializers.CharField(source='cycle_period', required=False, default='FY 2025-26 Annual')
    kpiScore = serializers.DecimalField(source='kpi_score', max_digits=4, decimal_places=2, required=False, default=0)
    selfRating = serializers.DecimalField(source='self_rating', max_digits=4, decimal_places=2, required=False, default=0)
    managerRating = serializers.DecimalField(source='manager_rating', max_digits=4, decimal_places=2, required=False, default=0)
    finalScore = serializers.DecimalField(source='final_score', max_digits=4, decimal_places=2, required=False, default=0)
    managerComments = serializers.CharField(source='manager_comments', required=False, allow_blank=True, default='')
    promotionRecommended = serializers.BooleanField(source='promotion_recommended', required=False, default=False)
    recommendedIncrementPct = serializers.DecimalField(source='recommended_increment_pct', max_digits=5, decimal_places=2, required=False, default=0)

    class Meta:
        model = EmployeeAppraisal
        fields = '__all__'




class PunchMachineConfigSerializer(serializers.ModelSerializer):
    machineName = serializers.CharField(source='machine_name', required=False)
    baseUrl = serializers.CharField(source='base_url', required=False)
    corporateId = serializers.CharField(source='corporate_id', required=False)
    isActive = serializers.BooleanField(source='is_active', required=False)
    lastSyncTime = serializers.DateTimeField(source='last_sync_time', required=False, allow_null=True)
    lastRecordToken = serializers.CharField(source='last_record_token', required=False, allow_blank=True)

    class Meta:
        model = PunchMachineConfig
        fields = ['id', 'machine_name', 'base_url', 'corporate_id', 'username',
                  'is_active', 'last_sync_time', 'last_record_token', 'created_at', 'updated_at',
                  'machineName', 'baseUrl', 'corporateId', 'isActive', 'lastSyncTime', 'lastRecordToken']
        extra_kwargs = {'password': {'write_only': True}}

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        for camel, snake in [
            ('machineName', 'machine_name'),
            ('baseUrl', 'base_url'),
            ('corporateId', 'corporate_id'),
            ('isActive', 'is_active'),
            ('lastRecordToken', 'last_record_token'),
        ]:
            if camel in data:
                ret[snake] = data[camel]
        return ret


class PunchLogSerializer(UniqueTogetherCheckMixin, serializers.ModelSerializer):
    empCode = serializers.CharField(source='emp_code', required=False)
    empName = serializers.CharField(source='emp_name', required=False, allow_blank=True)
    punchDatetime = serializers.DateTimeField(source='punch_datetime', required=False)
    punchDate = serializers.DateField(source='punch_date', required=False, allow_null=True)
    machineId = serializers.CharField(source='machine_id', required=False, allow_blank=True)
    mFlag = serializers.CharField(source='m_flag', required=False, allow_blank=True)
    empCardNo = serializers.CharField(source='emp_card_no', required=False, allow_blank=True)
    isMapped = serializers.BooleanField(source='is_mapped', required=False)
    erpEmployee = serializers.CharField(source='erp_employee_id', required=False, allow_null=True)
    syncedToAttendance = serializers.BooleanField(source='synced_to_attendance', required=False)
    syncError = serializers.CharField(source='sync_error', required=False, allow_blank=True)
    sourceTable = serializers.CharField(source='source_table', required=False, allow_blank=True)

    class Meta:
        model = PunchLog
        fields = '__all__'


class BiometricEmployeeMappingSerializer(serializers.ModelSerializer):
    machineEmpCode = serializers.CharField(source='machine_emp_code', required=True)
    employeeId = serializers.CharField(source='employee_id', required=True)
    employeeCode = serializers.CharField(source='employee_code', required=False, allow_blank=True)
    employeeName = serializers.CharField(source='employee_name', required=False, allow_blank=True)
    deviceCardNo = serializers.CharField(source='device_card_no', required=False, allow_blank=True)
    isActive = serializers.BooleanField(source='is_active', required=False, default=True)
    mappedBy = serializers.CharField(source='mapped_by', required=False, allow_blank=True)
    createdAt = serializers.DateTimeField(source='created_at', read_only=True)
    updatedAt = serializers.DateTimeField(source='updated_at', read_only=True)

    class Meta:
        model = BiometricEmployeeMapping
        fields = [
            'id', 'machine_emp_code', 'employee', 'employee_code', 'employee_name',
            'device_card_no', 'is_active', 'mapped_by', 'notes', 'created_at', 'updated_at',
            'machineEmpCode', 'employeeId', 'employeeCode', 'employeeName',
            'deviceCardNo', 'isActive', 'mappedBy', 'createdAt', 'updatedAt'
        ]

    def to_internal_value(self, data):
        ret = super().to_internal_value(data)
        for camel, snake in [
            ('machineEmpCode', 'machine_emp_code'),
            ('employeeId', 'employee'),
            ('employeeCode', 'employee_code'),
            ('employeeName', 'employee_name'),
            ('deviceCardNo', 'device_card_no'),
            ('isActive', 'is_active'),
            ('mappedBy', 'mapped_by'),
        ]:
            if camel in data:
                if snake == 'employee':
                    from apps.authentication.models import User
                    emp = User.objects.filter(id=data[camel]).first()
                    if emp:
                        ret['employee'] = emp
                else:
                    ret[snake] = data[camel]
        return ret
