from apps.core.softdelete import SoftDeleteModel
from django.db import models
from django.utils import timezone


class FinancialYear(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    name = models.CharField(max_length=64)
    fy_code = models.CharField(max_length=32, unique=True)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=32, default='Active')
    closed_date = models.DateField(null=True, blank=True)
    closed_by = models.CharField(max_length=128, blank=True)

    def __str__(self):
        return f"{self.name} ({self.fy_code})"


class ChartOfAccount(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    account_code = models.CharField(max_length=64, unique=True)
    account_name = models.CharField(max_length=255)
    account_group = models.CharField(max_length=128, blank=True)
    category = models.CharField(max_length=64, default='Assets')
    account_type = models.CharField(max_length=64, default='Asset')
    opening_balance = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    current_balance = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    tax_applicability = models.BooleanField(default=False)
    status = models.CharField(max_length=32, default='Active')

    def __str__(self):
        return f"{self.account_code} - {self.account_name}"


class TaxMaster(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    tax_code = models.CharField(max_length=64, unique=True)
    tax_name = models.CharField(max_length=128)
    tax_type = models.CharField(max_length=64, default='GST Combination')
    rate_percent = models.DecimalField(max_digits=6, decimal_places=2, default=18.0)
    cgst_rate = models.DecimalField(max_digits=6, decimal_places=2, default=9.0)
    sgst_rate = models.DecimalField(max_digits=6, decimal_places=2, default=9.0)
    igst_rate = models.DecimalField(max_digits=6, decimal_places=2, default=18.0)
    hsn_sac_code = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=32, default='Active')

    def __str__(self):
        return f"{self.tax_name} ({self.rate_percent}%)"


class CostCenter(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    cost_center_code = models.CharField(max_length=64, unique=True)
    cost_center_name = models.CharField(max_length=128)
    department = models.CharField(max_length=128, blank=True)
    manager_name = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=32, default='Active')

    def __str__(self):
        return f"{self.cost_center_code} - {self.cost_center_name}"


class SalesInvoice(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    invoice_number = models.CharField(max_length=64, unique=True)
    invoice_date = models.DateField()
    due_date = models.DateField()
    customer_id = models.CharField(max_length=64)
    customer_code = models.CharField(max_length=64, blank=True, default='')
    customer_name = models.CharField(max_length=255)
    customer_gstin = models.CharField(max_length=32, blank=True)
    billing_address = models.TextField(blank=True, default='')
    shipping_address = models.TextField(blank=True, default='')
    place_of_supply = models.CharField(max_length=128, default='Gujarat (24)')
    sales_order_id = models.CharField(max_length=64, blank=True)
    sales_order_number = models.CharField(max_length=64, blank=True)
    customer_po_number = models.CharField(max_length=64, blank=True)
    project_id = models.CharField(max_length=64, blank=True)
    job_number = models.CharField(max_length=64, blank=True)
    delivery_challan_number = models.CharField(max_length=64, blank=True, default='')
    e_way_bill_number = models.CharField(max_length=64, blank=True, default='')
    # e-invoice (IRN) - filled from the e-invoice portal / GSP after the invoice is registered
    irn = models.CharField(max_length=64, blank=True, default='')
    ack_no = models.CharField(max_length=32, blank=True, default='')
    ack_date = models.DateTimeField(null=True, blank=True)
    einvoice_status = models.CharField(max_length=16, blank=True, default='')   # '' / Generated / Cancelled
    signed_qr_code = models.TextField(blank=True, default='')      # signed QR text returned with the IRN (printed on the invoice)
    qr_code_image = models.TextField(blank=True, default='')       # base64 PNG of that QR, when the provider sends one
    payment_terms = models.CharField(max_length=128, blank=True)
    terms_and_conditions = models.TextField(blank=True, default='')
    items = models.JSONField(default=list)
    taxable_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    subtotal = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    discount_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    cgst_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    sgst_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    igst_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    cgst_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    sgst_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    igst_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    tax_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    round_off = models.DecimalField(max_digits=6, decimal_places=2, default=0.0)
    grand_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    paid_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    outstanding_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    status = models.CharField(max_length=64, default='Draft')
    payment_status = models.CharField(max_length=64, default='Unpaid')
    created_by = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-invoice_date']

    def __str__(self):
        return f"{self.invoice_number} - {self.customer_name} (₹{self.grand_total})"

    def save(self, *args, **kwargs):
        # outstanding always follows the total and what was paid, whichever screen created the document
        from decimal import Decimal as _D
        self.outstanding_amount = max(_D('0'), _D(str(self.grand_total or 0)) - _D(str(self.paid_amount or 0)))
        super().save(*args, **kwargs)


class PurchaseInvoice(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    invoice_number = models.CharField(max_length=64, unique=True)
    vendor_invoice_number = models.CharField(max_length=128, blank=True)
    invoice_date = models.DateField()
    due_date = models.DateField()
    supplier_id = models.CharField(max_length=64)
    supplier_name = models.CharField(max_length=255)
    supplier_gstin = models.CharField(max_length=32, blank=True)
    po_number = models.CharField(max_length=64, blank=True)
    grn_number = models.CharField(max_length=64, blank=True)
    project_id = models.CharField(max_length=64, blank=True)
    job_number = models.CharField(max_length=64, blank=True)
    payment_terms = models.CharField(max_length=128, blank=True)
    items = models.JSONField(default=list)
    taxable_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    cgst_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    sgst_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    igst_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    grand_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    paid_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    outstanding_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    status = models.CharField(max_length=64, default='Draft')
    payment_status = models.CharField(max_length=64, default='Unpaid')
    created_by = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-invoice_date']

    def __str__(self):
        return f"{self.invoice_number} - {self.supplier_name}"

    def derived_taxable(self):
        """Taxable value for bills saved without one (older screens): the lines, else the total less GST."""
        from decimal import Decimal as _D
        lines = sum((_D(str(i.get('quantity') or i.get('qty') or 0)) * _D(str(i.get('unitPrice') or i.get('unit_price') or i.get('rate') or 0))
                     for i in (self.items or []) if isinstance(i, dict)), _D('0'))
        taxes = sum((_D(str(x or 0)) for x in (self.cgst_amount, self.sgst_amount, self.igst_amount)), _D('0'))
        gross = _D(str(self.grand_total or 0)) - taxes
        if lines > 0 and (gross <= 0 or abs(lines - gross) < 1):
            return lines
        return max(gross, _D('0'))

    def save(self, *args, **kwargs):
        # outstanding always follows the total and what was paid, whichever screen created the document
        from decimal import Decimal as _D
        if not _D(str(self.taxable_amount or 0)):
            self.taxable_amount = self.derived_taxable()
        self.outstanding_amount = max(_D('0'), _D(str(self.grand_total or 0)) - _D(str(self.paid_amount or 0)))
        super().save(*args, **kwargs)


class CustomerReceipt(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    receipt_number = models.CharField(max_length=64, unique=True)
    receipt_date = models.DateField()
    date = models.DateField(null=True, blank=True)
    customer_id = models.CharField(max_length=64)
    customer_name = models.CharField(max_length=255)
    sales_invoice_number = models.CharField(max_length=64, blank=True)
    payment_mode = models.CharField(max_length=64, default='Bank Transfer')
    bank_name = models.CharField(max_length=128, blank=True)
    bank_account_id = models.CharField(max_length=64, blank=True, default='')
    bank_cash_account_code = models.CharField(max_length=64, blank=True, default='')
    bank_cash_account_name = models.CharField(max_length=128, blank=True, default='')
    amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    amount_paid = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    tds_deducted_by_customer = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    allocations = models.JSONField(default=list, blank=True)
    reference_number = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=64, default='Received')
    remarks = models.TextField(blank=True)
    created_by = models.CharField(max_length=128, blank=True)

    def __str__(self):
        return f"{self.receipt_number} - {self.customer_name} (₹{self.amount})"

    def save(self, *args, **kwargs):
        # the screens send either amount or amount_paid: keep both the same, so every report reads one figure
        if not self.amount and self.amount_paid:
            self.amount = self.amount_paid
        elif not self.amount_paid and self.amount:
            self.amount_paid = self.amount
        super().save(*args, **kwargs)


class SupplierPayment(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    payment_number = models.CharField(max_length=64, unique=True)
    payment_date = models.DateField()
    supplier_id = models.CharField(max_length=64)
    supplier_name = models.CharField(max_length=255)
    purchase_invoice_number = models.CharField(max_length=64, blank=True)
    payment_mode = models.CharField(max_length=64, default='Bank Transfer')
    bank_name = models.CharField(max_length=128, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)   # cash actually paid (net of TDS)
    tds_section = models.CharField(max_length=16, blank=True, default='')
    tds_rate = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    tds_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    allocations = models.JSONField(default=list, blank=True)   # advance adjusted against bills
    reference_number = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=64, default='Paid')
    remarks = models.TextField(blank=True)
    created_by = models.CharField(max_length=128, blank=True)

    def __str__(self):
        return f"{self.payment_number} - {self.supplier_name} (₹{self.amount})"


class JournalEntry(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    journal_number = models.CharField(max_length=64, unique=True)
    journal_date = models.DateField()
    voucher_type = models.CharField(max_length=64, default='Journal')
    narration = models.TextField()
    lines = models.JSONField(default=list)
    total_debit = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    total_credit = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    status = models.CharField(max_length=64, default='Posted')
    created_by = models.CharField(max_length=128, blank=True)

    class Meta:
        verbose_name = 'Journal Entry'
        verbose_name_plural = 'Journal Entries'

    def __str__(self):
        return f"{self.journal_number} ({self.voucher_type})"


class JobCostingSummary(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    job_number = models.CharField(max_length=64, unique=True)
    product_name = models.CharField(max_length=255, blank=True)
    customer_name = models.CharField(max_length=255, blank=True)
    sales_order_value = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    invoiced_value = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    received_value = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    material_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    labour_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    machine_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    subcontract_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    overhead_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    total_actual_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    profit = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    margin_percent = models.DecimalField(max_digits=6, decimal_places=2, default=0.0)

    class Meta:
        verbose_name = 'Job Costing Summary'
        verbose_name_plural = 'Job Costing Summaries'

    def __str__(self):
        return f"Costing: {self.job_number} - Margin: {self.margin_percent}%"


class CreditNote(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    credit_note_number = models.CharField(max_length=64, unique=True)
    credit_note_date = models.DateField()
    customer_id = models.CharField(max_length=64)
    customer_name = models.CharField(max_length=255)
    original_invoice_number = models.CharField(max_length=64, blank=True)
    reason = models.CharField(max_length=255, default='Price Difference / Return')
    taxable_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    tax_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    total_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    status = models.CharField(max_length=64, default='Approved')
    created_by = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-credit_note_date']

    def __str__(self):
        return f"{self.credit_note_number} - {self.customer_name} (₹{self.total_amount})"


class DebitNote(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    debit_note_number = models.CharField(max_length=64, unique=True)
    debit_note_date = models.DateField()
    supplier_id = models.CharField(max_length=64)
    supplier_name = models.CharField(max_length=255)
    original_invoice_number = models.CharField(max_length=64, blank=True)
    reason = models.CharField(max_length=255, default='Goods Return / Rate Difference')
    taxable_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    tax_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    total_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    status = models.CharField(max_length=64, default='Approved')
    created_by = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-debit_note_date']

    def __str__(self):
        return f"{self.debit_note_number} - {self.supplier_name} (₹{self.total_amount})"


class BankAccount(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    account_name = models.CharField(max_length=255, blank=True)
    account_type = models.CharField(max_length=64, default='Current')
    bank_name = models.CharField(max_length=255)
    account_number = models.CharField(max_length=128)
    ifsc_code = models.CharField(max_length=64, blank=True)
    branch = models.CharField(max_length=255, blank=True)
    branch_name = models.CharField(max_length=255, blank=True)
    gl_account_code = models.CharField(max_length=64, blank=True)
    opening_balance = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    current_balance = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    status = models.CharField(max_length=32, default='Active')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.bank_name} - {self.account_number}"


class ContraVoucher(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    contra_number = models.CharField(max_length=64, unique=True)
    contra_date = models.DateField()
    contra_type = models.CharField(max_length=64, default='Bank_to_Bank')
    from_account_id = models.CharField(max_length=64, blank=True)
    from_account_name = models.CharField(max_length=255)
    from_account_code = models.CharField(max_length=64, blank=True)
    to_account_id = models.CharField(max_length=64, blank=True)
    to_account_name = models.CharField(max_length=255)
    to_account_code = models.CharField(max_length=64, blank=True)
    amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    reference_number = models.CharField(max_length=128, blank=True)
    narration = models.TextField(blank=True)
    status = models.CharField(max_length=64, default='Posted')
    created_by = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-contra_date']

    def __str__(self):
        return f"{self.contra_number} ({self.from_account_name} -> {self.to_account_name}: ₹{self.amount})"


class ExpenseEntry(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    expense_number = models.CharField(max_length=64, unique=True)
    expense_date = models.DateField()
    category = models.CharField(max_length=128, default='Power & Electricity')
    claimed_by = models.CharField(max_length=128, blank=True)
    vendor_name = models.CharField(max_length=255, blank=True)
    sub_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    tax_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    grand_total = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    tds_section = models.CharField(max_length=16, blank=True, default='')
    tds_rate = models.DecimalField(max_digits=6, decimal_places=3, default=0)
    tds_amount = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    vendor_pan = models.CharField(max_length=16, blank=True, default='')
    payment_mode = models.CharField(max_length=64, default='Bank_Transfer')
    bank_cash_account_name = models.CharField(max_length=128, blank=True)
    project_id = models.CharField(max_length=64, blank=True)
    job_number = models.CharField(max_length=64, blank=True)
    cost_center_code = models.CharField(max_length=64, blank=True)
    description = models.TextField(blank=True)
    remarks = models.TextField(blank=True)
    status = models.CharField(max_length=64, default='Pending_Approval')
    approved_by = models.CharField(max_length=128, blank=True)
    created_by = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-expense_date', '-created_at']
        verbose_name = 'Expense Entry'
        verbose_name_plural = 'Expense Entries'

    def __str__(self):
        return f"{self.expense_number} - {self.category} (₹{self.grand_total})"


class FixedAsset(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    asset_code = models.CharField(max_length=64, unique=True)
    asset_name = models.CharField(max_length=255)
    category = models.CharField(max_length=128, default='Plant & Machinery')
    purchase_date = models.DateField()
    purchase_cost = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    supplier_name = models.CharField(max_length=255, blank=True)
    invoice_number = models.CharField(max_length=128, blank=True)
    location = models.CharField(max_length=255, default='Bay-3 Heavy Machine Shop')
    department = models.CharField(max_length=128, blank=True)
    useful_life_years = models.IntegerField(default=10)
    depreciation_method = models.CharField(max_length=32, default='WDV')
    depreciation_rate = models.DecimalField(max_digits=6, decimal_places=2, default=15.0)
    residual_value = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    accumulated_depreciation = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    current_book_value = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    status = models.CharField(max_length=64, default='Active')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['asset_code']

    def __str__(self):
        return f"{self.asset_code} - {self.asset_name} (₹{self.current_book_value})"


class EWayBill(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    eway_bill_no = models.CharField(max_length=32, unique=True)
    invoice_number = models.CharField(max_length=64, blank=True, default='')
    invoice_date = models.DateField(null=True, blank=True)
    delivery_challan_number = models.CharField(max_length=64, blank=True, default='')
    customer_id = models.CharField(max_length=64, blank=True, default='')
    customer_name = models.CharField(max_length=255)
    customer_gstin = models.CharField(max_length=32, blank=True, default='')
    delivery_address = models.TextField(blank=True, default='')
    delivery_pincode = models.CharField(max_length=16, blank=True, default='')
    transporter_name = models.CharField(max_length=255, blank=True, default='')
    transporter_id = models.CharField(max_length=64, blank=True, default='')
    vehicle_number = models.CharField(max_length=64, blank=True, default='')
    distance_km = models.IntegerField(default=100)
    consignment_value = models.DecimalField(max_digits=16, decimal_places=2, default=0.0)
    valid_from = models.DateTimeField(default=timezone.now)
    valid_upto = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=32, default='Active')
    remarks = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'GST E-Way Bill'
        verbose_name_plural = 'GST E-Way Bills'

    def __str__(self):
        return f"{self.eway_bill_no} - {self.customer_name} ({self.vehicle_number})"




# Ledger engine models (kept in their own module)
from .ledger_models import *  # noqa: F401,F403,E402
from .finance_models import *  # noqa: F401,F403,E402
