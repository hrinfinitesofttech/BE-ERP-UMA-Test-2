from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .ledger_views import (
    AccountGroupViewSet, LedgerViewSet, VoucherViewSet, DepreciationAssetViewSet, StockItemViewSet,
    PaymentRequestViewSet, ReportView, SetupView, DayBookView,
)
from . import finance_views as FV
from . import gst_views as GV
from .views import (
    FinancialYearViewSet, ChartOfAccountViewSet, TaxMasterViewSet,
    CostCenterViewSet, SalesInvoiceViewSet, PurchaseInvoiceViewSet,
    CustomerReceiptViewSet, SupplierPaymentViewSet, JournalEntryViewSet,
    JobCostingSummaryViewSet, CreditNoteViewSet, DebitNoteViewSet,
    BankAccountViewSet, ContraVoucherViewSet, ExpenseEntryViewSet,
    FixedAssetViewSet, AccountingDashboardMetricsView, EWayBillViewSet
)

router = DefaultRouter()
router.register('financial-years', FinancialYearViewSet, basename='financial-year')
router.register('chart-of-accounts', ChartOfAccountViewSet, basename='chart-of-account')
router.register('taxes', TaxMasterViewSet, basename='tax')
router.register('cost-centers', CostCenterViewSet, basename='cost-center')
router.register('sales-invoices', SalesInvoiceViewSet, basename='sales-invoice')
router.register('purchase-invoices', PurchaseInvoiceViewSet, basename='purchase-invoice')
router.register('customer-receipts', CustomerReceiptViewSet, basename='customer-receipt')
router.register('supplier-payments', SupplierPaymentViewSet, basename='supplier-payment')
router.register('journal-entries', JournalEntryViewSet, basename='journal-entry')
router.register('job-costings', JobCostingSummaryViewSet, basename='job-costing')
router.register('credit-notes', CreditNoteViewSet, basename='credit-note')
router.register('debit-notes', DebitNoteViewSet, basename='debit-note')
router.register('bank-accounts', BankAccountViewSet, basename='bank-account')
router.register('contra-vouchers', ContraVoucherViewSet, basename='contra-voucher')
router.register('contra-entries', ContraVoucherViewSet, basename='contra-entry')
router.register('expenses', ExpenseEntryViewSet, basename='expense')
router.register('expense-entries', ExpenseEntryViewSet, basename='expense-entry')
router.register('fixed-assets', FixedAssetViewSet, basename='fixed-asset')
router.register('eway-bills', EWayBillViewSet, basename='eway-bill')
router.register('ewaybills', EWayBillViewSet, basename='ewaybill')

router.register('account-groups', AccountGroupViewSet, basename='account-group')
router.register('ledgers', LedgerViewSet, basename='ledger')
router.register('vouchers', VoucherViewSet, basename='voucher')
router.register('depreciation-assets', DepreciationAssetViewSet, basename='depreciation-asset')
router.register('stock-items', StockItemViewSet, basename='stock-item')
router.register('payment-requests', PaymentRequestViewSet, basename='payment-request')

for _name, _vs in [('tds-sections', FV.TDSSectionViewSet), ('tds-entries', FV.TDSEntryViewSet), ('hsn-codes', FV.HSNMasterViewSet), ('gst-payments', FV.GSTPaymentViewSet),
                   ('partnership-deeds', FV.PartnershipDeedViewSet), ('partners', FV.PartnerViewSet), ('partner-transactions', FV.PartnerTransactionViewSet),
                   ('profit-distributions', FV.ProfitDistributionViewSet), ('job-cost-entries', FV.JobCostEntryViewSet), ('finance-loans', FV.FinanceLoanViewSet),
                   ('bank-instruments', FV.BankInstrumentViewSet), ('budget-lines', FV.BudgetLineViewSet), ('compliance-items', FV.ComplianceItemViewSet)]:
    router.register(_name, _vs, basename=_name)

FV.install_lock_guard([SalesInvoiceViewSet, PurchaseInvoiceViewSet, CustomerReceiptViewSet, SupplierPaymentViewSet, JournalEntryViewSet, CreditNoteViewSet,
                       DebitNoteViewSet, ContraVoucherViewSet, ExpenseEntryViewSet, VoucherViewSet, FV.PartnerTransactionViewSet, FV.JobCostEntryViewSet])

urlpatterns = [
    path('gst-tools/data-check/', GV.DataCheckView.as_view(), name='gst-data-check'),
    path('gst-tools/validate/', GV.ValidateView.as_view(), name='gst-validate'),
    path('gst-tools/settings/', GV.SettingsView.as_view(), name='gst-integration-settings'),
    path('gst-tools/einvoice/', GV.EInvoiceListView.as_view(), name='gst-einvoice-list'),
    path('gst-tools/einvoice-bulk/', GV.EInvoiceJsonView.as_view(), name='gst-einvoice-bulk'),
    path('gst-tools/einvoice/<str:invoice>/json/', GV.EInvoiceJsonView.as_view(), name='gst-einvoice-json'),
    path('gst-tools/einvoice/<str:invoice>/record/', GV.EInvoiceRecordView.as_view(), name='gst-einvoice-record'),
    path('gst-tools/einvoice/<str:invoice>/generate/', GV.EInvoiceGenerateView.as_view(), name='gst-einvoice-generate'),
    path('gst-tools/einvoice/<str:invoice>/reconcile/', GV.EInvoiceReconcileView.as_view(), name='gst-einvoice-reconcile'),
    path('gst-tools/einvoice/<str:invoice>/cancel/', GV.EInvoiceCancelView.as_view(), name='gst-einvoice-cancel'),
    path('gst-tools/einvoice/<str:invoice>/detail/', GV.EInvoiceDetailView.as_view(), name='gst-einvoice-detail'),
    path('gst-tools/einvoice/<str:invoice>/document/', GV.EInvoiceDocumentView.as_view(), name='gst-einvoice-document'),
    path('gst-tools/connection-test/', GV.ConnectionTestView.as_view(), name='gst-connection-test'),
    path('gst-tools/eway/generate/', GV.EwayGenerateView.as_view(), name='gst-eway-generate'),
    path('gst-tools/eway/', GV.EwayListView.as_view(), name='gst-eway-list'),
    path('gst-tools/eway/json/', GV.EwayJsonView.as_view(), name='gst-eway-json'),
    path('gst-tools/eway/record/', GV.EwayRecordView.as_view(), name='gst-eway-record'),
    path('gst-tools/eway/<str:ewb_no>/detail/', GV.EwayDetailView.as_view(), name='gst-eway-detail'),
    path('gst-tools/eway/<str:ewb_no>/update-vehicle/', GV.EwayUpdateVehicleView.as_view(), name='gst-eway-update-vehicle'),
    path('gst-tools/eway/<str:ewb_no>/cancel/', GV.EwayCancelView.as_view(), name='gst-eway-cancel'),
    path('gst-tools/logs/', GV.LogsView.as_view(), name='gst-logs'),
    path('gst-tools/return/<str:kind>/', GV.ReturnJsonView.as_view(), name='gst-return-json'),
    path('policy/', FV.PolicyView.as_view(), name='accounting-policy'),
    path('closing/', FV.ClosingView.as_view(), name='accounting-closing'),
    path('advances/', FV.AdvancesView.as_view(), name='accounting-advances'),
    path('advances/auto-apply/', FV.AdvancesAutoApplyView.as_view(), name='accounting-advances-auto'),
    path('finance-reports/<str:kind>/', FV.FinanceReportView.as_view(), name='accounting-finance-report'),
    path('reports/<str:kind>/', ReportView.as_view(), name='accounting-report'),
    path('setup/<str:action_name>/', SetupView.as_view(), name='accounting-setup'),
    path('day-book/', DayBookView.as_view(), name='accounting-day-book'),
    path('dashboard-metrics/', AccountingDashboardMetricsView.as_view(), name='accounting-dashboard-metrics'),
    path('', include(router.urls)),
]


