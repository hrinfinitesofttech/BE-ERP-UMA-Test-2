from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    DesignationViewSet, EmployeeDocumentViewSet, ShiftMasterViewSet,
    AttendanceRecordViewSet, LeaveTypeViewSet, LeaveBalanceViewSet,
    LeaveRequestViewSet, WFHRequestViewSet,
    MissedPunchRequestViewSet, AttendanceRegularizationViewSet,
    OvertimeRecordViewSet, EarlyCheckoutRequestViewSet,
    SalaryComponentViewSet, SalaryStructureViewSet, PayrollRecordViewSet,
    EmployeeAdvanceLoanViewSet, ReimbursementExpenseViewSet,
    EmployeeOnboardingViewSet, EmployeeTransferViewSet,
    EmployeePromotionViewSet, EmployeeExitViewSet, HolidayViewSet,
    EmployeeAppraisalViewSet, EmployeeDashboardView,
    PunchMachineConfigViewSet, PunchLogViewSet, PunchMachineSyncView, PunchMachineAutoSyncView,
    BiometricEmployeeMappingViewSet,
)
from . import wage_sheet
from .letter_views import CompanyPolicyView, HRLetterViewSet
from .record_views import FullFinalSettlementViewSet, ShiftRosterViewSet

router = DefaultRouter()
router.register('designations', DesignationViewSet, basename='designation')
router.register('employee-documents', EmployeeDocumentViewSet, basename='employee-document')
router.register('shifts', ShiftMasterViewSet, basename='shift')
router.register('shift-rosters', ShiftRosterViewSet, basename='hr-shift-roster')
router.register('full-final-settlements', FullFinalSettlementViewSet, basename='hr-full-final-settlement')
router.register('attendance-records', AttendanceRecordViewSet, basename='attendance-record')
router.register('leave-types', LeaveTypeViewSet, basename='leave-type')
router.register('leave-balances', LeaveBalanceViewSet, basename='leave-balance')
router.register('leave-requests', LeaveRequestViewSet, basename='leave-request')
router.register('wfh-requests', WFHRequestViewSet, basename='wfh-request')
router.register('missed-punches', MissedPunchRequestViewSet, basename='missed-punch')
router.register('regularizations', AttendanceRegularizationViewSet, basename='regularization')
router.register('overtime-records', OvertimeRecordViewSet, basename='overtime-record')
router.register('early-checkouts', EarlyCheckoutRequestViewSet, basename='early-checkout')
router.register('salary-components', SalaryComponentViewSet, basename='salary-component')
router.register('salary-structures', SalaryStructureViewSet, basename='salary-structure')
router.register('payroll-records', PayrollRecordViewSet, basename='payroll-record')
router.register('advance-loans', EmployeeAdvanceLoanViewSet, basename='advance-loan')
router.register('reimbursements', ReimbursementExpenseViewSet, basename='reimbursement')
router.register('employee-onboardings', EmployeeOnboardingViewSet, basename='employee-onboarding')
router.register('employee-transfers', EmployeeTransferViewSet, basename='employee-transfer')
router.register('employee-promotions', EmployeePromotionViewSet, basename='employee-promotion')
router.register('employee-exits', EmployeeExitViewSet, basename='employee-exit')
router.register('holidays', HolidayViewSet, basename='holiday')
router.register('employee-appraisals', EmployeeAppraisalViewSet, basename='employee-appraisal')
router.register('punch-machine-configs', PunchMachineConfigViewSet, basename='punch-machine-config')
router.register('punch-logs', PunchLogViewSet, basename='punch-log')
router.register('biometric-mappings', BiometricEmployeeMappingViewSet, basename='biometric-mapping')
router.register('letters', HRLetterViewSet, basename='hr-letter')

urlpatterns = [
    path('employee-dashboard/', EmployeeDashboardView.as_view(), name='employee-dashboard'),
    path('punch-machine/sync/', PunchMachineSyncView.as_view(), name='punch-machine-sync'),
    path('punch-machine/auto-sync/', PunchMachineAutoSyncView.as_view(), name='punch-machine-auto-sync'),
    path('company-policy/', CompanyPolicyView.as_view(), name='company-policy'),
    path('wage-sheet/', wage_sheet.Sheet.as_view(), name='wage-sheet'),
    path('wage-sheet/export/', wage_sheet.Export.as_view(), name='wage-sheet-export'),
    path('wage-sheet/employee/<str:employee_id>/', wage_sheet.EmployeeMonth.as_view(), name='wage-sheet-employee'),
    path('wage-sheet/rates/', wage_sheet.Rates.as_view(), name='wage-sheet-rates'),
    path('wage-sheet/advances/', wage_sheet.Advances.as_view(), name='wage-sheet-advances'),
    path('wage-sheet/advances/<int:pk>/', wage_sheet.AdvanceDetail.as_view(), name='wage-sheet-advance'),
    path('wage-sheet/pay/', wage_sheet.Pay.as_view(), name='wage-sheet-pay'),
    path('wage-sheet/unpay/', wage_sheet.Unpay.as_view(), name='wage-sheet-unpay'),
    path('wage-sheet/correct-day/', wage_sheet.CorrectDay.as_view(), name='wage-sheet-correct-day'),
    path('wage-sheet/settings/', wage_sheet.Settings.as_view(), name='wage-sheet-settings'),
    path('', include(router.urls)),
]
