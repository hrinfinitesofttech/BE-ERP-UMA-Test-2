"""
URL configuration for erp_backend project.
"""

from . import batch_views
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework.routers import DefaultRouter

from apps.organization.views import DepartmentViewSet, RoleViewSet
from apps.authentication.views import EmployeeViewSet, LoginView, CurrentUserView, ChangePasswordView
from apps.core.views import (
    CompanySettingView,
    NumberingSettingViewSet,
    AuditLogViewSet,
    NotificationViewSet,
)
from apps.core.deleted_views import DeletedRecordsView
from apps.hr.letter_views import CompanyPolicyView, HRLetterViewSet
from apps.core.system_views import SystemHealthView, SystemDeployView, SystemClearDataView
from apps.crm.views import (
    LeadViewSet,
    CustomerViewSet,
    ContactViewSet,
    EnquiryViewSet,
    OpportunityViewSet,
    FollowUpViewSet,
    SiteVisitViewSet,
    ExhibitionViewSet,
    QuotationViewSet,
    CustomerPOViewSet,
    SalesOrderViewSet,
    ActivityViewSet,
)
from apps.projects.views import (
    ProjectJobMasterViewSet,
    ProjectPlanningStageViewSet,
    ProjectMilestoneViewSet,
    ProjectTaskViewSet,
    DepartmentAssignmentViewSet,
    ProjectIssueViewSet,
    ProjectDelayViewSet,
    CustomerChangeRequestViewSet,
    ProjectCostViewSet,
    ProjectDocumentViewSet,
    MasterTaskViewSet,
)
from apps.designer import design_files
from apps.designer.views import (
    DesignJobViewSet,
    CustomerRequirementViewSet,
    Drawing2DViewSet,
    Design3DModelViewSet,
    BOMHeaderViewSet,
    DesignRevisionLogViewSet,
    TechnicalDocumentItemViewSet,
    DesignTaskViewSet,
    AssemblyDrawingViewSet,
)
from apps.purchase.views import (
    SupplierViewSet,
    SupplierContactViewSet,
    PurchaseRequisitionViewSet,
    RequestForQuotationViewSet,
    SupplierQuotationViewSet,
    QuotationComparisonViewSet,
    PurchaseOrderViewSet,
    PurchaseReturnViewSet,
    MaterialRequirementViewSet,
)
from apps.store.views import (
    ItemCategoryViewSet,
    UOMMasterViewSet,
    ItemMasterViewSet,
    WarehouseViewSet,
    WarehouseLocationViewSet,
    GoodsReceiptNoteViewSet,
    QCInspectionViewSet,
    StockBalanceViewSet,
    StockReservationViewSet,
    MaterialIssueViewSet,
    MaterialReturnViewSet,
    StockLedgerEntryViewSet,
    ScrapEntryViewSet,
    StockTransferViewSet,
    StockAdjustmentViewSet,
)
from apps.production.views import (
    ManufacturingJobViewSet,
    ProductionPlanViewSet,
    WorkCenterViewSet,
    RoutingOperationViewSet,
    WorkOrderViewSet,
    ProductionOrderViewSet,
    ProductionScheduleItemViewSet,
    ProductionEntryViewSet,
    WIPRecordViewSet,
    ProductionHoldViewSet,
    ReworkOrderViewSet,
    ProductionScrapViewSet,
    FinishedGoodsItemViewSet,
    ProductionMaterialRequestViewSet,
    DispatchOrderViewSet,
    PackingOrderViewSet,
    ProductionCompletionViewSet,
    WorkerMasterViewSet,
    WorkerDailyRoutineViewSet,
)
from apps.maintenance.views import (
    InternalAssetViewSet,
    CustomerMachineViewSet,
    ServiceRequestViewSet,
    PreventiveMaintenancePlanViewSet,
    BreakdownRecordViewSet,
    ServiceVisitViewSet,
    AMCContractViewSet,
    ServiceWorkOrderViewSet,
    ServicePartIssueViewSet,
    ServicePartReturnViewSet,
    ServiceReportViewSet,
    WarrantyRecordViewSet,
    ServiceContractViewSet,
    DowntimeRecordViewSet,
)
from apps.crm.expense_views import ExhibitionExpenseViewSet
from apps.hr.record_views import FullFinalSettlementViewSet, ShiftRosterViewSet
from apps.hr.views import (
    DesignationViewSet,
    EmployeeDocumentViewSet,
    ShiftMasterViewSet,
    AttendanceRecordViewSet,
    LeaveTypeViewSet,
    LeaveBalanceViewSet,
    LeaveRequestViewSet,
    WFHRequestViewSet,
    MissedPunchRequestViewSet,
    AttendanceRegularizationViewSet,
    OvertimeRecordViewSet,
    EarlyCheckoutRequestViewSet,
    SalaryComponentViewSet,
    SalaryStructureViewSet,
    PayrollRecordViewSet,
    EmployeeAdvanceLoanViewSet,
    ReimbursementExpenseViewSet,
    HolidayViewSet,
    EmployeeOnboardingViewSet,
    EmployeeTransferViewSet,
    EmployeePromotionViewSet,
    EmployeeExitViewSet,
    EmployeeAppraisalViewSet,
    EmployeeDashboardView,
)
from apps.accounting.views import (
    FinancialYearViewSet,
    ChartOfAccountViewSet,
    TaxMasterViewSet,
    CostCenterViewSet,
    SalesInvoiceViewSet,
    PurchaseInvoiceViewSet,
    CustomerReceiptViewSet,
    SupplierPaymentViewSet,
    JournalEntryViewSet,
    JobCostingSummaryViewSet,
    CreditNoteViewSet,
    DebitNoteViewSet,
    BankAccountViewSet,
    ContraVoucherViewSet,
    ExpenseEntryViewSet,
    FixedAssetViewSet,
    EWayBillViewSet,
)
from apps.integration.views import (
    ApprovalItemViewSet,
    ERPAlertItemViewSet,
    Job360APIView,
)

# Root API router exposing convenient top-level endpoints
api_router = DefaultRouter()
# Core & Org
api_router.register(r'departments', DepartmentViewSet, basename='department')
api_router.register(r'roles', RoleViewSet, basename='role')
api_router.register(r'employees', EmployeeViewSet, basename='employee')
api_router.register(r'numbering', NumberingSettingViewSet, basename='numbering')
api_router.register(r'audit-logs', AuditLogViewSet, basename='audit-log')
api_router.register(r'notifications', NotificationViewSet, basename='notification')

# CRM Endpoints
api_router.register(r'leads', LeadViewSet, basename='lead')
api_router.register(r'customers', CustomerViewSet, basename='customer')
api_router.register(r'contacts', ContactViewSet, basename='contact')
api_router.register(r'enquiries', EnquiryViewSet, basename='enquiry')
api_router.register(r'opportunities', OpportunityViewSet, basename='opportunity')
api_router.register(r'followups', FollowUpViewSet, basename='followup')
api_router.register(r'visits', SiteVisitViewSet, basename='visit')
api_router.register(r'exhibitions', ExhibitionViewSet, basename='exhibition')
api_router.register(r'exhibition-expenses', ExhibitionExpenseViewSet, basename='exhibition-expense')
api_router.register(r'quotations', QuotationViewSet, basename='quotation')
api_router.register(r'customer-pos', CustomerPOViewSet, basename='customer-po')
api_router.register(r'sales-orders', SalesOrderViewSet, basename='sales-order')
api_router.register(r'activities', ActivityViewSet, basename='activity')

# Project Management
api_router.register(r'projects', ProjectJobMasterViewSet, basename='project')
api_router.register(r'project-jobs', ProjectJobMasterViewSet, basename='project-job')
api_router.register(r'planning-stages', ProjectPlanningStageViewSet, basename='planning-stage')
from apps.projects.planning_record_views import ProjectPlanningRecordViewSet  # noqa: E402
from apps.projects.data_reset import DataResetView  # noqa: E402
from apps.store.item_list import ItemListFormatView, ItemListImportView  # noqa: E402
api_router.register(r'planning-records', ProjectPlanningRecordViewSet, basename='planning-record')
api_router.register(r'project-milestones', ProjectMilestoneViewSet, basename='project-milestone')
api_router.register(r'project-tasks', ProjectTaskViewSet, basename='project-task')
api_router.register(r'master-tasks', MasterTaskViewSet, basename='master-task')
api_router.register(r'project-issues', ProjectIssueViewSet, basename='project-issue')
api_router.register(r'project-delays', ProjectDelayViewSet, basename='project-delay')
api_router.register(r'change-requests', CustomerChangeRequestViewSet, basename='change-request')
api_router.register(r'project-documents', ProjectDocumentViewSet, basename='project-document')
api_router.register(r'documents', ProjectDocumentViewSet, basename='document')
api_router.register(r'department-assignments', DepartmentAssignmentViewSet, basename='department-assignment')
api_router.register(r'project-costs', ProjectCostViewSet, basename='project-cost')

# Design & Engineering
api_router.register(r'design-jobs', DesignJobViewSet, basename='design-job')
api_router.register(r'design-tasks', DesignTaskViewSet, basename='design-task')
api_router.register(r'design-requirements', CustomerRequirementViewSet, basename='design-requirement')
api_router.register(r'customer-requirements', CustomerRequirementViewSet, basename='customer-requirement')
api_router.register(r'drawings-2d', Drawing2DViewSet, basename='drawing-2d')
api_router.register(r'models-3d', Design3DModelViewSet, basename='model-3d')
api_router.register(r'assembly-drawings', AssemblyDrawingViewSet, basename='assembly-drawing')
api_router.register(r'boms', BOMHeaderViewSet, basename='bom')
api_router.register(r'bom-headers', BOMHeaderViewSet, basename='bom-header')
api_router.register(r'design-revisions', DesignRevisionLogViewSet, basename='design-revision')
api_router.register(r'technical-documents', TechnicalDocumentItemViewSet, basename='technical-document')
api_router.register(r'design-documents', TechnicalDocumentItemViewSet, basename='design-document')

# Purchase & Procurement
api_router.register(r'material-requirements', MaterialRequirementViewSet, basename='material-requirement')
api_router.register(r'mrp', MaterialRequirementViewSet, basename='mrp')
api_router.register(r'suppliers', SupplierViewSet, basename='supplier')
api_router.register(r'purchase-requisitions', PurchaseRequisitionViewSet, basename='purchase-requisition')
api_router.register(r'indents', PurchaseRequisitionViewSet, basename='indent')
api_router.register(r'rfqs', RequestForQuotationViewSet, basename='rfq')
api_router.register(r'supplier-quotations', SupplierQuotationViewSet, basename='supplier-quotation')
api_router.register(r'quotation-comparisons', QuotationComparisonViewSet, basename='quotation-comparison')
api_router.register(r'purchase-orders', PurchaseOrderViewSet, basename='purchase-order')
api_router.register(r'purchase-returns', PurchaseReturnViewSet, basename='purchase-return')

# Store & Inventory
api_router.register(r'item-categories', ItemCategoryViewSet, basename='item-category')
api_router.register(r'uoms', UOMMasterViewSet, basename='uom')
api_router.register(r'items', ItemMasterViewSet, basename='item')
api_router.register(r'warehouses', WarehouseViewSet, basename='warehouse')
api_router.register(r'warehouse-locations', WarehouseLocationViewSet, basename='warehouse-location')
api_router.register(r'grns', GoodsReceiptNoteViewSet, basename='grn')
api_router.register(r'goods-receipt-notes', GoodsReceiptNoteViewSet, basename='goods-receipt-note')
api_router.register(r'qc-inspections', QCInspectionViewSet, basename='qc-inspection')
api_router.register(r'stock', StockBalanceViewSet, basename='stock')
api_router.register(r'stock-balances', StockBalanceViewSet, basename='stock-balance')
api_router.register(r'stock-reservations', StockReservationViewSet, basename='stock-reservation')
api_router.register(r'material-issues', MaterialIssueViewSet, basename='material-issue')
api_router.register(r'material-returns', MaterialReturnViewSet, basename='material-return')
api_router.register(r'stock-transfers', StockTransferViewSet, basename='stock-transfer')
api_router.register(r'stock-adjustments', StockAdjustmentViewSet, basename='stock-adjustment')
api_router.register(r'stock-ledger', StockLedgerEntryViewSet, basename='stock-ledger')
api_router.register(r'scrap', ScrapEntryViewSet, basename='scrap')

# Production & Shopfloor
api_router.register(r'manufacturing-jobs', ManufacturingJobViewSet, basename='manufacturing-job')
api_router.register(r'production-plans', ProductionPlanViewSet, basename='production-plan')
api_router.register(r'work-centers', WorkCenterViewSet, basename='work-center')
api_router.register(r'routing-operations', RoutingOperationViewSet, basename='routing-operation')
api_router.register(r'work-orders', WorkOrderViewSet, basename='work-order')
api_router.register(r'production-orders', ProductionOrderViewSet, basename='production-order')
api_router.register(r'production-schedules', ProductionScheduleItemViewSet, basename='production-schedule')
api_router.register(r'production-entries', ProductionEntryViewSet, basename='production-entry')
api_router.register(r'wip-records', WIPRecordViewSet, basename='wip-record')
api_router.register(r'production-holds', ProductionHoldViewSet, basename='production-hold')
api_router.register(r'rework-orders', ReworkOrderViewSet, basename='rework-order')
api_router.register(r'production-scraps', ProductionScrapViewSet, basename='production-scrap')
api_router.register(r'finished-goods', FinishedGoodsItemViewSet, basename='finished-good')
api_router.register(r'production-completions', ProductionCompletionViewSet, basename='production-completion')
api_router.register(r'production-material-requests', ProductionMaterialRequestViewSet, basename='production-material-request')
api_router.register(r'dispatch-orders', DispatchOrderViewSet, basename='dispatch-order')
api_router.register(r'dispatch', DispatchOrderViewSet, basename='dispatch')
api_router.register(r'packing-orders', PackingOrderViewSet, basename='packing-order')
api_router.register(r'packing', PackingOrderViewSet, basename='packing')
api_router.register(r'workers', WorkerMasterViewSet, basename='worker')
api_router.register(r'worker-routines', WorkerDailyRoutineViewSet, basename='worker-routine')

# Maintenance & Plant Service
api_router.register(r'internal-assets', InternalAssetViewSet, basename='internal-asset')
api_router.register(r'customer-machines', CustomerMachineViewSet, basename='customer-machine')
api_router.register(r'installations', CustomerMachineViewSet, basename='installation')
api_router.register(r'service-requests', ServiceRequestViewSet, basename='service-request')
api_router.register(r'pm-plans', PreventiveMaintenancePlanViewSet, basename='pm-plan')
api_router.register(r'breakdowns', BreakdownRecordViewSet, basename='breakdown')
api_router.register(r'service-visits', ServiceVisitViewSet, basename='service-visit')
api_router.register(r'amc-contracts', AMCContractViewSet, basename='amc-contract')
api_router.register(r'service-work-orders', ServiceWorkOrderViewSet, basename='service-work-order')
api_router.register(r'service-part-issues', ServicePartIssueViewSet, basename='service-part-issue')
api_router.register(r'service-part-returns', ServicePartReturnViewSet, basename='service-part-return')
api_router.register(r'service-reports', ServiceReportViewSet, basename='service-report')
api_router.register(r'warranty-records', WarrantyRecordViewSet, basename='warranty-record')
api_router.register(r'service-contracts', ServiceContractViewSet, basename='service-contract')
api_router.register(r'downtime-records', DowntimeRecordViewSet, basename='downtime-record')

# HR & Payroll
api_router.register(r'designations', DesignationViewSet, basename='designation')
api_router.register(r'employee-documents', EmployeeDocumentViewSet, basename='employee-document')
api_router.register(r'shifts', ShiftMasterViewSet, basename='shift')
api_router.register(r'shift-rosters', ShiftRosterViewSet, basename='shift-roster')
api_router.register(r'full-final-settlements', FullFinalSettlementViewSet, basename='full-final-settlement')
api_router.register(r'attendance-records', AttendanceRecordViewSet, basename='attendance-record')
api_router.register(r'leave-types', LeaveTypeViewSet, basename='leave-type')
api_router.register(r'leave-balances', LeaveBalanceViewSet, basename='leave-balance')
api_router.register(r'leave-requests', LeaveRequestViewSet, basename='leave-request')
api_router.register(r'wfh-requests', WFHRequestViewSet, basename='wfh-request')
api_router.register(r'missed-punches', MissedPunchRequestViewSet, basename='missed-punch')
api_router.register(r'missed-punch-requests', MissedPunchRequestViewSet, basename='missed-punch-request')
api_router.register(r'regularizations', AttendanceRegularizationViewSet, basename='regularization')
api_router.register(r'attendance-regularizations', AttendanceRegularizationViewSet, basename='attendance-regularization')
api_router.register(r'overtime-records', OvertimeRecordViewSet, basename='overtime-record')
api_router.register(r'early-checkouts', EarlyCheckoutRequestViewSet, basename='early-checkout')
api_router.register(r'early-checkout-requests', EarlyCheckoutRequestViewSet, basename='early-checkout-request')
api_router.register(r'salary-components', SalaryComponentViewSet, basename='salary-component')
api_router.register(r'salary-structures', SalaryStructureViewSet, basename='salary-structure')
api_router.register(r'payroll-records', PayrollRecordViewSet, basename='payroll-record')
api_router.register(r'advance-loans', EmployeeAdvanceLoanViewSet, basename='advance-loan')
api_router.register(r'employee-advances', EmployeeAdvanceLoanViewSet, basename='employee-advance')
api_router.register(r'reimbursements', ReimbursementExpenseViewSet, basename='reimbursement')
api_router.register(r'holidays', HolidayViewSet, basename='holiday')
api_router.register(r'employee-onboardings', EmployeeOnboardingViewSet, basename='employee-onboarding')
api_router.register(r'employee-transfers', EmployeeTransferViewSet, basename='employee-transfer')
api_router.register(r'employee-promotions', EmployeePromotionViewSet, basename='employee-promotion')
api_router.register(r'employee-exits', EmployeeExitViewSet, basename='employee-exit')
api_router.register(r'employee-appraisals', EmployeeAppraisalViewSet, basename='employee-appraisal')
api_router.register(r'appraisals', EmployeeAppraisalViewSet, basename='appraisal')
api_router.register(r'hr-letters', HRLetterViewSet, basename='hr-letters')

# Accounting & Finance
api_router.register(r'financial-years', FinancialYearViewSet, basename='financial-year')
api_router.register(r'chart-of-accounts', ChartOfAccountViewSet, basename='chart-of-account')
api_router.register(r'taxes', TaxMasterViewSet, basename='tax')
api_router.register(r'cost-centers', CostCenterViewSet, basename='cost-center')
api_router.register(r'sales-invoices', SalesInvoiceViewSet, basename='sales-invoice')
api_router.register(r'purchase-invoices', PurchaseInvoiceViewSet, basename='purchase-invoice')
api_router.register(r'customer-receipts', CustomerReceiptViewSet, basename='customer-receipt')
api_router.register(r'supplier-payments', SupplierPaymentViewSet, basename='supplier-payment')
api_router.register(r'journal-entries', JournalEntryViewSet, basename='journal-entry')
api_router.register(r'job-costings', JobCostingSummaryViewSet, basename='job-costing')
api_router.register(r'credit-notes', CreditNoteViewSet, basename='credit-note')
api_router.register(r'debit-notes', DebitNoteViewSet, basename='debit-note')
api_router.register(r'bank-accounts', BankAccountViewSet, basename='bank-account')
api_router.register(r'contra-entries', ContraVoucherViewSet, basename='contra-entry')
api_router.register(r'contra-vouchers', ContraVoucherViewSet, basename='contra-voucher')
api_router.register(r'expenses', ExpenseEntryViewSet, basename='expense')
api_router.register(r'expense-entries', ExpenseEntryViewSet, basename='expense-entry')
api_router.register(r'fixed-assets', FixedAssetViewSet, basename='fixed-asset')
api_router.register(r'eway-bills', EWayBillViewSet, basename='eway-bill')
api_router.register(r'ewaybills', EWayBillViewSet, basename='ewaybill')

# Integration & Approvals
api_router.register(r'approvals', ApprovalItemViewSet, basename='approval')
api_router.register(r'alerts', ERPAlertItemViewSet, basename='alert')

from apps.core.approvals_inbox import ApprovalsInbox
from apps.core.approval_routes import ApprovalRoutes

urlpatterns = [
    path('admin/', admin.site.urls),

    # Direct top-level convenience endpoints matching frontend conventions
    path('api/auth/login/', LoginView.as_view(), name='api-login'),
    path('api/auth/me/', CurrentUserView.as_view(), name='api-me'),
    path('api/auth/change-password/', ChangePasswordView.as_view(), name='api-change-password'),
    path('api/company/', CompanySettingView.as_view(), name='api-company'),
    path('api/deleted-records/', DeletedRecordsView.as_view(), name='api-deleted-records'),
    path('api/batch/', batch_views.batch, name='api-batch'),
    path('api/data-changes/', batch_views.data_changes, name='api-data-changes'),
    path('api/health/', SystemHealthView.as_view(), name='api-health'),
    path('api/data-reset/', DataResetView.as_view(), name='api-data-reset'),
    path('api/items/item-list-format/', ItemListFormatView.as_view(), name='api-item-list-format'),
    path('api/items/item-list-import/', ItemListImportView.as_view(), name='api-item-list-import'),
    path('api/system/health/', SystemHealthView.as_view(), name='api-system-health'),
    path('api/system/deploy/', SystemDeployView.as_view(), name='api-system-deploy'),
    path('api/system/clear-all-data/', SystemClearDataView.as_view(), name='api-system-clear-all-data'),
    path('api/job-360/<str:job_number>/', Job360APIView.as_view(), name='api-job-360-detail'),
    path('api/job-360/', Job360APIView.as_view(), name='api-job-360-query'),
    path('api/hr/employee-dashboard/', EmployeeDashboardView.as_view(), name='api-hr-employee-dashboard'),
    path('api/employee-dashboard/', EmployeeDashboardView.as_view(), name='api-employee-dashboard'),
    path('api/company-policy/', CompanyPolicyView.as_view(), name='api-company-policy'),

    # Modular Namespaced URLs (mounted before the root convenience router so
    # that prefixes like api/projects/* are not swallowed by its <pk> routes)
    path('api/design-files/', design_files.DesignFileUpload.as_view(), name='api-design-files'),
    path('api/design-files/<str:pk>/download/', design_files.DesignFileDownload.as_view(), name='api-design-file-download'),
    path('api/projects/', include('apps.projects.urls')),

    path('api/approvals-inbox/', ApprovalsInbox.as_view()),
    path('api/approval-routes/', ApprovalRoutes.as_view()),
    path('api/', include(api_router.urls)),

    path('api/auth/', include('apps.authentication.urls')),
    path('api/org/', include('apps.organization.urls')),
    path('api/core/', include('apps.core.urls')),
    path('api/crm/', include('apps.crm.urls')),
    path('api/designer/', include('apps.designer.urls')),
    path('api/nesting/', include('apps.nesting.urls')),
    path('api/purchase/', include('apps.purchase.urls')),
    path('api/store/', include('apps.store.urls')),
    path('api/production/', include('apps.production.urls')),
    path('api/maintenance/', include('apps.maintenance.urls')),
    path('api/hr/', include('apps.hr.urls')),
    path('api/accounting/', include('apps.accounting.urls')),
    path('api/integration/', include('apps.integration.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
