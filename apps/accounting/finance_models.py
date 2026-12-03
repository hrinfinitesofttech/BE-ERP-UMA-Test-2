"""
Finance & control layer on top of the double-entry engine: policy (lock date, approval limits), TDS, HSN, GST payments,
partners, job costing (WIP / finished goods / COGS), loans, cheques / guarantees / LCs, budget, compliance and the
accounts closing checklist.
"""
from decimal import Decimal

from django.db import models

from apps.core.softdelete import SoftDeleteModel

TXN_TYPES = [
    ('capital', 'Capital introduced'), ('additional_capital', 'Additional capital'), ('drawing', 'Personal drawing'),
    ('remuneration', 'Partner remuneration'), ('interest_on_capital', 'Interest on capital'),
    ('interest_on_drawings', 'Interest on drawings'), ('loan_received', 'Partner loan received'),
    ('loan_repaid', 'Partner loan repaid'), ('expense_paid', 'Business expense paid by partner'),
    ('profit_withdrawal', 'Profit withdrawal'), ('settlement', 'Settlement / retirement payment'),
]
JOB_COST_KINDS = [
    ('material', 'Raw material'), ('labour', 'Direct labour'), ('job_work', 'Job work'), ('overhead', 'Electricity & machinery'),
    ('consumables', 'Consumables'), ('packing_transport', 'Packing & transport'), ('rework', 'Rework'), ('other', 'Other'),
]


class AccountingPolicy(models.Model):
    """One row: books lock date, payment approval limits, company tax identity."""
    lock_date = models.DateField(null=True, blank=True)
    manager_limit = models.DecimalField(max_digits=14, decimal_places=2, default=10000)
    single_partner_limit = models.DecimalField(max_digits=14, decimal_places=2, default=100000)
    company_gstin = models.CharField(max_length=32, blank=True, default='')
    company_pan = models.CharField(max_length=16, blank=True, default='')
    state_code = models.CharField(max_length=4, default='24')
    msme_payment_days = models.IntegerField(default=45)
    inventory_method = models.CharField(max_length=16, default='Weighted Average')
    updated_by = models.CharField(max_length=128, blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class TDSSection(SoftDeleteModel):
    """TDS rate master: rates and thresholds change with the Finance Act, so they are data (effective dated), never hard-coded."""
    section = models.CharField(max_length=16)
    description = models.CharField(max_length=255, blank=True, default='')
    applies_to = models.CharField(max_length=32, default='Supplier')
    rate_individual = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    rate_company = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    rate_no_pan = models.DecimalField(max_digits=6, decimal_places=3, default=20)
    single_threshold = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    annual_threshold = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    remarks = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['section', '-effective_from']


class TDSEntry(SoftDeleteModel):
    entry_no = models.CharField(max_length=32, unique=True)
    entry_date = models.DateField()
    section = models.CharField(max_length=16)
    party_type = models.CharField(max_length=24, default='Supplier')
    party_id = models.CharField(max_length=64, blank=True, default='')
    party_name = models.CharField(max_length=255, blank=True, default='')
    party_pan = models.CharField(max_length=16, blank=True, default='')
    base_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    rate = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    tds_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    source_type = models.CharField(max_length=32, blank=True, default='')
    source_ref = models.CharField(max_length=64, blank=True, default='')
    financial_year = models.CharField(max_length=8, blank=True, default='')
    quarter = models.CharField(max_length=2, blank=True, default='')
    deposited = models.BooleanField(default=False)
    challan_no = models.CharField(max_length=64, blank=True, default='')
    challan_date = models.DateField(null=True, blank=True)
    deposit_voucher_no = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-entry_date', '-id']


class HSNMaster(SoftDeleteModel):
    code = models.CharField(max_length=16, unique=True)
    description = models.CharField(max_length=255, blank=True, default='')
    kind = models.CharField(max_length=8, default='Goods')
    gst_rate = models.DecimalField(max_digits=5, decimal_places=2, default=18)
    status = models.CharField(max_length=16, default='Active')

    class Meta:
        ordering = ['code']


class GSTPayment(SoftDeleteModel):
    payment_no = models.CharField(max_length=32, unique=True)
    period = models.CharField(max_length=7)   # YYYY-MM
    payment_date = models.DateField()
    output_cgst = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    output_sgst = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    output_igst = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    itc_cgst = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    itc_sgst = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    itc_igst = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    cash_paid = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    bank_name = models.CharField(max_length=128, blank=True, default='')
    challan_no = models.CharField(max_length=64, blank=True, default='')
    remarks = models.CharField(max_length=255, blank=True, default='')
    created_by = models.CharField(max_length=128, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-payment_date', '-id']


class PartnershipDeed(SoftDeleteModel):
    firm_name = models.CharField(max_length=255)
    deed_date = models.DateField(null=True, blank=True)
    registration_no = models.CharField(max_length=64, blank=True, default='')
    interest_on_capital_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    interest_on_drawings_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    remuneration_terms = models.TextField(blank=True, default='')
    terms = models.TextField(blank=True, default='')
    document_url = models.CharField(max_length=512, blank=True, default='')
    is_current = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Partner(SoftDeleteModel):
    name = models.CharField(max_length=200, unique=True)
    pan = models.CharField(max_length=16, blank=True, default='')
    mobile = models.CharField(max_length=20, blank=True, default='')
    email = models.CharField(max_length=128, blank=True, default='')
    address = models.TextField(blank=True, default='')
    bank_name = models.CharField(max_length=128, blank=True, default='')
    bank_account_no = models.CharField(max_length=32, blank=True, default='')
    bank_ifsc = models.CharField(max_length=16, blank=True, default='')
    joining_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, default='Active')
    capital_ratio = models.DecimalField(max_digits=6, decimal_places=2, default=50)
    profit_ratio = models.DecimalField(max_digits=6, decimal_places=2, default=50)
    is_working_partner = models.BooleanField(default=True)
    remuneration_monthly = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    user_id = models.CharField(max_length=64, blank=True, default='')   # ERP login of this partner (for approvals)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return self.name


class PartnerTransaction(SoftDeleteModel):
    txn_no = models.CharField(max_length=32, unique=True)
    txn_date = models.DateField()
    partner = models.ForeignKey(Partner, on_delete=models.PROTECT, related_name='transactions')
    txn_type = models.CharField(max_length=24, choices=TXN_TYPES)
    amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    tds_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    payment_mode = models.CharField(max_length=32, default='Bank Transfer')
    bank_name = models.CharField(max_length=128, blank=True, default='')
    ledger_name = models.CharField(max_length=200, blank=True, default='')   # expense ledger for 'expense_paid'
    reference = models.CharField(max_length=128, blank=True, default='')
    narration = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(max_length=16, default='Approved')   # Requested / Approved / Rejected
    approvals = models.JSONField(default=list, blank=True)
    created_by = models.CharField(max_length=128, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-txn_date', '-id']


class ProfitDistribution(SoftDeleteModel):
    dist_no = models.CharField(max_length=32, unique=True)
    financial_year = models.CharField(max_length=8)
    distribution_date = models.DateField()
    net_profit = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    distributable = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    lines = models.JSONField(default=list, blank=True)   # [{partnerId, partner, ratio, amount}]
    status = models.CharField(max_length=16, default='Draft')   # Draft / Approved
    approvals = models.JSONField(default=list, blank=True)
    remarks = models.CharField(max_length=255, blank=True, default='')
    created_by = models.CharField(max_length=128, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-distribution_date', '-id']


class JobCostEntry(SoftDeleteModel):
    entry_no = models.CharField(max_length=32, unique=True)
    entry_date = models.DateField()
    job_number = models.CharField(max_length=64, db_index=True)
    project_id = models.CharField(max_length=64, blank=True, default='')
    kind = models.CharField(max_length=24, choices=JOB_COST_KINDS, default='material')
    description = models.CharField(max_length=255, blank=True, default='')
    quantity = models.DecimalField(max_digits=14, decimal_places=2, default=0)   # hours / kg / units
    rate = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    is_estimate = models.BooleanField(default=False)   # estimated cost (not posted) vs actual cost (posted to WIP)
    source_type = models.CharField(max_length=32, blank=True, default='')   # MaterialIssue / Manual
    source_ref = models.CharField(max_length=64, blank=True, default='')
    created_by = models.CharField(max_length=128, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-entry_date', '-id']


class JobCostStatus(models.Model):
    """Where a job's cost sits: WIP -> Finished Goods -> Cost of Goods Sold."""
    job_number = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=16, default='WIP')   # WIP / Completed / Sold
    wip_value = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    fg_value = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    cogs_value = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    completed_on = models.DateField(null=True, blank=True)
    sold_invoice = models.CharField(max_length=64, blank=True, default='')


class FinanceLoan(SoftDeleteModel):
    loan_no = models.CharField(max_length=32, unique=True)
    lender = models.CharField(max_length=200)
    loan_type = models.CharField(max_length=32, default='Term Loan')   # Term Loan / Cash Credit / Overdraft / Vehicle / Partner Loan
    sanctioned_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    interest_rate = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    tenure_months = models.IntegerField(default=0)
    emi_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    start_date = models.DateField()
    limit_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)   # CC / OD limit
    utilized_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    security = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(max_length=16, default='Active')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-start_date', '-id']


class LoanEMI(models.Model):
    loan = models.ForeignKey(FinanceLoan, on_delete=models.CASCADE, related_name='emis')
    seq = models.IntegerField()
    due_date = models.DateField()
    principal = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    interest = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    paid = models.BooleanField(default=False)
    paid_date = models.DateField(null=True, blank=True)
    voucher_no = models.CharField(max_length=64, blank=True, default='')

    class Meta:
        ordering = ['loan_id', 'seq']


class BankInstrument(SoftDeleteModel):
    KINDS = [('Cheque Issued', 'Cheque Issued'), ('Cheque Received', 'Cheque Received'), ('Bank Guarantee', 'Bank Guarantee'),
             ('Performance Guarantee', 'Performance Guarantee'), ('Letter of Credit', 'Letter of Credit'), ('Retention Money', 'Retention Money')]
    ref_no = models.CharField(max_length=32, unique=True)
    kind = models.CharField(max_length=32, choices=KINDS)
    instrument_no = models.CharField(max_length=64, blank=True, default='')
    party_name = models.CharField(max_length=255, blank=True, default='')
    bank_name = models.CharField(max_length=128, blank=True, default='')
    amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    margin_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    issue_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)   # cheque date / BG expiry / LC expiry / retention release date
    linked_ref = models.CharField(max_length=64, blank=True, default='')   # invoice / PO / job
    status = models.CharField(max_length=24, default='Open')   # Open / Presented / Cleared / Bounced / Released / Expired / Cancelled
    remarks = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']


class BudgetLine(SoftDeleteModel):
    financial_year = models.CharField(max_length=8)
    month = models.IntegerField(default=0)   # 1-12 calendar month; 0 = whole year
    head = models.CharField(max_length=200)   # ledger name or ledger group name
    department = models.CharField(max_length=100, blank=True, default='')
    budget_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    note = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['financial_year', 'head', 'month']


class ComplianceItem(SoftDeleteModel):
    name = models.CharField(max_length=200)
    category = models.CharField(max_length=64, default='Statutory')
    applicable = models.BooleanField(default=True)
    authority = models.CharField(max_length=128, blank=True, default='')
    registration_no = models.CharField(max_length=64, blank=True, default='')
    frequency = models.CharField(max_length=24, default='Yearly')
    due_date = models.DateField(null=True, blank=True)
    last_filed_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, default='Pending')   # Pending / Filed / Overdue / Not applicable
    reminder_days = models.IntegerField(default=15)
    responsible = models.CharField(max_length=128, blank=True, default='')
    document_url = models.CharField(max_length=512, blank=True, default='')
    notes = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['due_date', 'name']


class ClosingTask(models.Model):
    period_type = models.CharField(max_length=8)   # daily / monthly / yearly
    period_key = models.CharField(max_length=10)   # YYYY-MM-DD / YYYY-MM / 2026-27
    task_key = models.CharField(max_length=40)
    done = models.BooleanField(default=True)
    done_by = models.CharField(max_length=128, blank=True, default='')
    done_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('period_type', 'period_key', 'task_key')]


class IntegrationSetting(models.Model):
    """How e-invoice / e-way bill reach the government portal: Manual (the ERP makes the file, you upload it - free) or
    through a paid GSP / API provider. The keys are kept here and never sent back to the screen."""
    pk_id = models.IntegerField(default=1, unique=True)
    einvoice_mode = models.CharField(max_length=8, default='manual')   # manual / api
    eway_mode = models.CharField(max_length=8, default='manual')
    provider = models.CharField(max_length=32, default='none')   # none / gstinapi / gstzen / other
    base_url = models.CharField(max_length=255, blank=True, default='')
    client_id = models.CharField(max_length=128, blank=True, default='')
    client_secret = models.CharField(max_length=255, blank=True, default='')
    gst_username = models.CharField(max_length=64, blank=True, default='')
    gst_password = models.CharField(max_length=128, blank=True, default='')
    sandbox = models.BooleanField(default=True)
    api_gstin = models.CharField(max_length=15, blank=True, default='')        # GSTIN the API user belongs to (sandbox: the test GSTIN)
    auth_token = models.CharField(max_length=255, blank=True, default='')      # provider session, reused until it expires
    token_expiry = models.DateTimeField(null=True, blank=True)
    eway_threshold = models.DecimalField(max_digits=14, decimal_places=2, default=50000)
    einvoice_turnover_cr = models.DecimalField(max_digits=8, decimal_places=2, default=10)   # aggregate turnover in crore (for the applicability note)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk_id=1)
        return obj
