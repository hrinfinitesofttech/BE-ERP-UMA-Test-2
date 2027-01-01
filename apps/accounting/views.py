from apps.core.softdelete import SoftDeleteViewSetMixin
from datetime import datetime, date, timedelta
from django.db.models import Q
from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action
from rest_framework.views import APIView
from rest_framework.response import Response
from django.utils import timezone
from .models import (
    FinancialYear, ChartOfAccount, TaxMaster, CostCenter,
    SalesInvoice, PurchaseInvoice, CustomerReceipt, SupplierPayment,
    JournalEntry, JobCostingSummary, CreditNote, DebitNote,
    BankAccount, ContraVoucher, ExpenseEntry, FixedAsset, EWayBill
)
from .serializers import (
    FinancialYearSerializer, ChartOfAccountSerializer, TaxMasterSerializer,
    CostCenterSerializer, SalesInvoiceSerializer, PurchaseInvoiceSerializer,
    CustomerReceiptSerializer, SupplierPaymentSerializer, JournalEntrySerializer,
    JobCostingSummarySerializer, CreditNoteSerializer, DebitNoteSerializer,
    BankAccountSerializer, ContraVoucherSerializer, ExpenseEntrySerializer, FixedAssetSerializer,
    EWayBillSerializer
)


class FinancialYearViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = FinancialYear.objects.all().order_by('-id')
    serializer_class = FinancialYearSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['name', 'fy_code']
    filterset_fields = ['status']


class ChartOfAccountViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ChartOfAccount.objects.all().order_by('-id')
    serializer_class = ChartOfAccountSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['account_code', 'account_name']
    filterset_fields = ['category', 'account_type', 'status']


class TaxMasterViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = TaxMaster.objects.all().order_by('-id')
    serializer_class = TaxMasterSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['tax_code', 'tax_name']
    filterset_fields = ['status', 'tax_type']


class CostCenterViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = CostCenter.objects.all().order_by('-id')
    serializer_class = CostCenterSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['cost_center_code', 'cost_center_name', 'department']
    filterset_fields = ['status']


def payment_amount_error(invoice, amount):
    """Why this amount cannot be paid against the invoice, or '' when it can.
    One rupee of slack covers the round-off between a bill and what is paid."""
    if amount <= 0:
        return 'Payment amount must be more than zero.'
    balance = max(0.0, float(invoice.grand_total or 0) - float(invoice.paid_amount or 0))
    if amount > balance + 1:
        return f'Payment of {amount:,.2f} is more than the balance of {balance:,.2f} on {invoice.invoice_number}.'
    return ''


class SalesInvoiceViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = SalesInvoice.objects.all().order_by('-created_at', '-id')
    serializer_class = SalesInvoiceSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['invoice_number', 'customer_name', 'job_number', 'sales_order_number']
    filterset_fields = ['status', 'payment_status', 'customer_id']

    def create(self, request, *args, **kwargs):
        import threading
        if not hasattr(self.__class__, '_create_lock'):
            self.__class__._create_lock = threading.Lock()

        with self.__class__._create_lock:
            data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
            if not data.get('id') and not data.get('invoice_number') and not data.get('invoiceNumber'):
                count = SalesInvoice.all_objects.count() + 1
                code = f"INV-2026-{count:04d}"
                while SalesInvoice.objects.filter(Q(id=code) | Q(invoice_number=code)).exists():
                    count += 1
                    code = f"INV-2026-{count:04d}"
                data['id'] = code
                data['invoice_number'] = code
            elif not data.get('id'):
                data['id'] = data.get('invoice_number') or data.get('invoiceNumber')
            if 'invoice_number' not in data:
                data['invoice_number'] = data.get('invoiceNumber') or data.get('id')
        if 'invoice_date' not in data:
            data['invoice_date'] = data.get('invoiceDate') or timezone.now().strftime('%Y-%m-%d')
        if 'due_date' not in data:
            data['due_date'] = data.get('dueDate') or data['invoice_date']
        if 'customer_id' not in data:
            data['customer_id'] = data.get('customerId') or 'CUST-001'
        if 'customer_name' not in data:
            data['customer_name'] = data.get('customerName') or 'Customer'
        if 'taxable_amount' not in data:
            data['taxable_amount'] = data.get('taxableAmount') or data.get('subTotal') or data.get('sub_total') or 0.0
        if 'cgst_amount' not in data:
            data['cgst_amount'] = data.get('cgstAmount') or 0.0
        if 'sgst_amount' not in data:
            data['sgst_amount'] = data.get('sgstAmount') or 0.0
        if 'igst_amount' not in data:
            data['igst_amount'] = data.get('igstAmount') or 0.0
        if 'grand_total' not in data:
            data['grand_total'] = data.get('grandTotal') or data.get('total') or 0.0
        if 'items' not in data:
            data['items'] = []

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='record-payment')
    def record_payment(self, request, pk=None):
        inv = self.get_object()
        amount_paid = float(request.data.get('amount') or request.data.get('amount_paid') or request.data.get('amountPaid') or 0.0)
        mode = request.data.get('payment_mode') or request.data.get('paymentMode') or 'Bank Transfer'
        ref = request.data.get('reference_number') or request.data.get('referenceNumber') or f"PAY-{timezone.now().strftime('%Y%m%d%H%M')}"
        
        error = payment_amount_error(inv, amount_paid)
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)

        inv.paid_amount = float(inv.paid_amount or 0.0) + amount_paid
        inv.outstanding_amount = max(0.0, float(inv.grand_total) - inv.paid_amount)
        if inv.outstanding_amount < 0.01:
            inv.outstanding_amount = 0.0
        if inv.outstanding_amount == 0.0:
            inv.payment_status = 'Paid'
            inv.status = 'Paid'
        else:
            inv.payment_status = 'Partially Paid'
            inv.status = 'Partially Paid'
        inv.save()

        # Auto create CustomerReceipt
        receipt_no = f"REC-{timezone.now().strftime('%Y%m%d')}-{CustomerReceipt.all_objects.count() + 1:03d}"
        receipt = CustomerReceipt.objects.create(
            id=receipt_no,
            receipt_number=receipt_no,
            receipt_date=timezone.now().date(),
            customer_id=inv.customer_id,
            customer_name=inv.customer_name,
            sales_invoice_number=inv.invoice_number,
            payment_mode=mode,
            bank_name=request.data.get('bank_name') or request.data.get('bankName', 'HDFC Bank Corporate A/c'),
            amount=amount_paid,
            reference_number=ref,
            status='Received',
            created_by=request.data.get('created_by') or 'Finance Dept'
        )

        return Response({
            'invoice': SalesInvoiceSerializer(inv).data,
            'receipt': CustomerReceiptSerializer(receipt).data
        })

    def update(self, request, *args, **kwargs):
        import json as _json
        from decimal import Decimal as _D, InvalidOperation as _InvOp
        inv = self.get_object()
        if inv.irn and (inv.einvoice_status or '').lower() != 'cancelled':
            allowed_keys = {
                'paid_amount', 'paidAmount', 'outstanding_amount', 'outstandingAmount',
                'payment_status', 'paymentStatus', 'status', 'e_way_bill_number', 'eWayBillNumber',
                'delivery_challan_number', 'deliveryChallanNumber', 'deliveryChallanNo',
            }
            field_map = {
                'invoiceNumber': 'invoice_number', 'invoiceDate': 'invoice_date', 'dueDate': 'due_date',
                'customerId': 'customer_id', 'customerName': 'customer_name', 'customerGstin': 'customer_gstin',
                'billingAddress': 'billing_address', 'shippingAddress': 'shipping_address',
                'placeOfSupply': 'place_of_supply', 'grandTotal': 'grand_total', 'subTotal': 'taxable_amount',
                'subtotal': 'taxable_amount', 'taxableAmount': 'taxable_amount', 'cgstAmount': 'cgst_amount',
                'sgstAmount': 'sgst_amount', 'igstAmount': 'igst_amount', 'taxTotal': 'tax_total',
            }
            blocked = []
            for k, new in request.data.items():
                if k in allowed_keys:
                    continue
                attr = field_map.get(k, k)
                if not hasattr(inv, attr):
                    continue
                cur = getattr(inv, attr)
                if cur == new:
                    continue
                if isinstance(cur, (list, dict)):
                    if _json.dumps(cur, sort_keys=True, default=str) == _json.dumps(new, sort_keys=True, default=str):
                        continue
                else:
                    try:
                        if _D(str(cur or 0)) == _D(str(new or 0)):
                            continue
                    except (_InvOp, ValueError, TypeError):
                        pass
                    if str(cur or '') == str(new or ''):
                        continue
                blocked.append(k)
            if blocked:
                return Response(
                    {'error': f'This invoice already has an IRN ({inv.irn[:12]}…) and is locked against edits ({", ".join(blocked[:5])}). Cancel the IRN within 24 hours or issue a Credit/Debit Note.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        inv = self.get_object()
        if inv.irn and (inv.einvoice_status or '').lower() != 'cancelled':
            return Response(
                {'error': f'Cannot delete invoice {inv.invoice_number} because an active IRN is registered on it. Cancel the IRN first.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['post'], url_path='post')
    def post_invoice(self, request, pk=None):
        inv = self.get_object()
        inv.status = 'Posted'
        inv.save()
        return Response(SalesInvoiceSerializer(inv).data)


class PurchaseInvoiceViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = PurchaseInvoice.objects.all().order_by('-created_at', '-id')
    serializer_class = PurchaseInvoiceSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['invoice_number', 'supplier_name', 'po_number', 'grn_number']
    filterset_fields = ['status', 'payment_status', 'supplier_id']

    @action(detail=True, methods=['post'], url_path='record-payment')
    def record_payment(self, request, pk=None):
        inv = self.get_object()
        amount_paid = float(request.data.get('amount') or request.data.get('amount_paid') or request.data.get('amountPaid') or 0.0)
        mode = request.data.get('payment_mode') or request.data.get('paymentMode') or 'Bank Transfer'
        ref = request.data.get('reference_number') or request.data.get('referenceNumber') or f"PAY-{timezone.now().strftime('%Y%m%d%H%M')}"
        
        error = payment_amount_error(inv, amount_paid)
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)

        inv.paid_amount = float(inv.paid_amount or 0.0) + amount_paid
        inv.outstanding_amount = max(0.0, float(inv.grand_total) - inv.paid_amount)
        if inv.outstanding_amount < 0.01:
            inv.outstanding_amount = 0.0
        if inv.outstanding_amount == 0.0:
            inv.payment_status = 'Paid'
            inv.status = 'Paid'
        else:
            inv.payment_status = 'Partially Paid'
            inv.status = 'Partially Paid'
        inv.save()

        # Auto create SupplierPayment
        pay_no = f"PAY-SUP-{timezone.now().strftime('%Y%m%d')}-{SupplierPayment.all_objects.count() + 1:03d}"
        payment = SupplierPayment.objects.create(
            id=pay_no,
            payment_number=pay_no,
            payment_date=timezone.now().date(),
            supplier_id=inv.supplier_id,
            supplier_name=inv.supplier_name,
            purchase_invoice_number=inv.invoice_number,
            payment_mode=mode,
            bank_name=request.data.get('bank_name') or request.data.get('bankName', 'State Bank of India'),
            amount=amount_paid,
            reference_number=ref,
            status='Paid',
            created_by=request.data.get('created_by') or 'Accounts Dept'
        )

        return Response({
            'invoice': PurchaseInvoiceSerializer(inv).data,
            'payment': SupplierPaymentSerializer(payment).data
        })


def _recompute_sales_invoice_paid(inv_ref):
    ref = str(inv_ref or '').strip()
    if not ref or ref.lower() in ('direct advance payment', 'direct payment', 'advance', 'direct_advance'):
        return
    inv = (SalesInvoice.objects.filter(invoice_number=ref).first()
           or SalesInvoice.objects.filter(id=ref).first())
    if not inv:
        return
    skip = {'draft', 'cancelled', 'canceled', 'rejected', 'void'}
    refs = {inv.invoice_number, inv.id}
    paid = 0.0
    for r in CustomerReceipt.objects.filter(sales_invoice_number__in=refs):
        if (r.status or '').strip().lower() in skip:
            continue
        paid += float(r.amount or r.amount_paid or 0.0) + float(r.tds_deducted_by_customer or 0.0)
    grand = float(inv.grand_total or 0.0)
    inv.paid_amount = round(paid, 2)
    inv.outstanding_amount = max(0.0, round(grand - paid, 2))
    if grand > 0 and inv.outstanding_amount <= 0.01:
        inv.payment_status = 'Paid'
        inv.status = 'Paid'
    elif paid > 0:
        inv.payment_status = 'Partially Paid'
        inv.status = 'Partially Paid'
    else:
        inv.payment_status = 'Unpaid'
        if (inv.status or '') in ('Paid', 'Partially Paid'):
            inv.status = 'Approved'
    inv.save()


def _recompute_purchase_invoice_paid(inv_ref):
    ref = str(inv_ref or '').strip()
    if not ref or ref.lower() in ('direct payment', 'direct advance payment', 'advance'):
        return
    inv = (PurchaseInvoice.objects.filter(invoice_number__iexact=ref).first()
           or PurchaseInvoice.objects.filter(id__iexact=ref).first()
           or PurchaseInvoice.objects.filter(vendor_invoice_number__iexact=ref).first())
    if not inv:
        return
    skip = {'draft', 'cancelled', 'canceled', 'rejected', 'void'}
    match_q = Q(purchase_invoice_number__iexact=inv.invoice_number) | Q(purchase_invoice_number__iexact=inv.id)
    if inv.vendor_invoice_number:
        match_q |= Q(purchase_invoice_number__iexact=inv.vendor_invoice_number)
    paid = 0.0
    for p in SupplierPayment.objects.filter(match_q):
        if (p.status or '').strip().lower() in skip:
            continue
        paid += float(p.amount or 0.0) + float(p.tds_amount or 0.0)
    grand = float(inv.grand_total or 0.0)
    inv.paid_amount = round(paid, 2)
    inv.outstanding_amount = max(0.0, round(grand - paid, 2))
    if grand > 0 and inv.outstanding_amount <= 0.01:
        inv.payment_status = 'Paid'
        inv.status = 'Paid'
    elif paid > 0:
        inv.payment_status = 'Partially Paid'
        inv.status = 'Partially Paid'
    else:
        inv.payment_status = 'Unpaid'
        if (inv.status or '') in ('Paid', 'Partially Paid'):
            inv.status = 'Posted'
    inv.save()
    try:
        from erp_backend import response_cache
        response_cache.tables_changed(['accounting_purchaseinvoice', 'accounting_supplierpayment'])
    except Exception:
        pass


class CustomerReceiptViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = CustomerReceipt.objects.all().order_by('-id')
    serializer_class = CustomerReceiptSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['receipt_number', 'customer_name', 'sales_invoice_number']
    filterset_fields = ['customer_id', 'status']

    def perform_create(self, serializer):
        receipt = serializer.save()
        _recompute_sales_invoice_paid(receipt.sales_invoice_number)

    def perform_update(self, serializer):
        old_ref = getattr(serializer.instance, 'sales_invoice_number', '')
        receipt = serializer.save()
        _recompute_sales_invoice_paid(old_ref)
        if receipt.sales_invoice_number != old_ref:
            _recompute_sales_invoice_paid(receipt.sales_invoice_number)

    def perform_destroy(self, instance):
        inv_ref = instance.sales_invoice_number
        super().perform_destroy(instance)
        _recompute_sales_invoice_paid(inv_ref)


class SupplierPaymentViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = SupplierPayment.objects.all().order_by('-id')
    serializer_class = SupplierPaymentSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['payment_number', 'supplier_name', 'purchase_invoice_number']
    filterset_fields = ['supplier_id', 'status']

    def perform_create(self, serializer):
        payment = serializer.save()
        _recompute_purchase_invoice_paid(payment.purchase_invoice_number)

    def perform_update(self, serializer):
        old_ref = getattr(serializer.instance, 'purchase_invoice_number', '')
        payment = serializer.save()
        _recompute_purchase_invoice_paid(old_ref)
        if payment.purchase_invoice_number != old_ref:
            _recompute_purchase_invoice_paid(payment.purchase_invoice_number)

    def perform_destroy(self, instance):
        inv_ref = instance.purchase_invoice_number
        super().perform_destroy(instance)
        _recompute_purchase_invoice_paid(inv_ref)


class JournalEntryViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = JournalEntry.objects.all().order_by('-id')
    serializer_class = JournalEntrySerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['journal_number', 'narration']
    filterset_fields = ['voucher_type', 'status']


class JobCostingSummaryViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = JobCostingSummary.objects.all().order_by('-id')
    serializer_class = JobCostingSummarySerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['job_number', 'product_name', 'customer_name']


class CreditNoteViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = CreditNote.objects.all().order_by('-created_at', '-id')
    serializer_class = CreditNoteSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['credit_note_number', 'customer_name', 'original_invoice_number']
    filterset_fields = ['customer_id', 'status']


class DebitNoteViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = DebitNote.objects.all().order_by('-created_at', '-id')
    serializer_class = DebitNoteSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['debit_note_number', 'supplier_name', 'original_invoice_number']
    filterset_fields = ['supplier_id', 'status']


class BankAccountViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = BankAccount.objects.all().order_by('-created_at', '-id')
    serializer_class = BankAccountSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['bank_name', 'account_name', 'account_number', 'ifsc_code']
    filterset_fields = ['account_type', 'status', 'is_active']

    def perform_create(self, serializer):
        req_id = serializer.validated_data.get('id') or self.request.data.get('id')
        if not req_id or BankAccount.all_objects.filter(id=req_id).exists():
            # Pick next free BANK-NN across all rows (including soft-deleted) so PK never collides
            import re as _re
            used_nums = [
                int(m.group(1))
                for bid in BankAccount.all_objects.values_list('id', flat=True)
                for m in [_re.match(r'^BANK-(\d+)$', str(bid or ''), _re.I)]
                if m
            ]
            nxt = (max(used_nums) + 1) if used_nums else 1
            req_id = f"BANK-{nxt:02d}"
            while BankAccount.all_objects.filter(id=req_id).exists():
                nxt += 1
                req_id = f"BANK-{nxt:02d}"

        opening = serializer.validated_data.get('opening_balance', 0)
        current = serializer.validated_data.get('current_balance', opening)
        acc_type = str(serializer.validated_data.get('account_type') or 'Current')
        acc_name = serializer.validated_data.get('account_name') or serializer.validated_data.get('bank_name', '')
        acc_num = str(serializer.validated_data.get('account_number') or '').strip()
        if not acc_num and 'cash' in acc_type.lower():
            acc_num = 'CASH'

        bank = serializer.save(
            id=req_id,
            account_name=acc_name,
            account_number=acc_num,
            opening_balance=opening,
            current_balance=current,
        )
        # Ensure a matching Ledger exists so Receipts, Contra, and Journals can post to it immediately
        try:
            from . import posting
            grp = 'Cash-in-hand' if 'cash' in acc_type.lower() else 'Bank Accounts'
            posting.get_ledger(bank.account_name or bank.bank_name, grp)
        except Exception:
            pass


class ContraVoucherViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ContraVoucher.objects.all().order_by('-created_at', '-id')
    serializer_class = ContraVoucherSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['contra_number', 'from_account_name', 'to_account_name', 'reference_number', 'narration']
    filterset_fields = ['contra_type', 'status']


class ExpenseEntryViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ExpenseEntry.objects.all().order_by('-created_at', '-id')
    serializer_class = ExpenseEntrySerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['expense_number', 'category', 'claimed_by', 'vendor_name', 'description']
    filterset_fields = ['category', 'status', 'payment_mode']

    @action(detail=True, methods=['post'], url_path='approve')
    def approve_expense(self, request, pk=None):
        expense = self.get_object()
        expense.status = 'Approved'
        expense.approved_by = request.data.get('approved_by') or request.data.get('approvedBy') or 'Super Admin'
        expense.save()
        return Response(ExpenseEntrySerializer(expense).data)


class FixedAssetViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = FixedAsset.objects.all().order_by('-created_at', '-id')
    serializer_class = FixedAssetSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['asset_code', 'asset_name', 'category', 'location']
    filterset_fields = ['category', 'status', 'depreciation_method']

    def update(self, request, *args, **kwargs):
        from decimal import Decimal
        asset = self.get_object()
        new_book = request.data.get('current_book_value', request.data.get('currentBookValue'))
        new_accum = request.data.get('accumulated_depreciation', request.data.get('accumulatedDepreciation'))
        if new_book is not None:
            try:
                if Decimal(str(new_book)) < 0:
                    return Response({'error': 'Current book value cannot be negative (depreciation exceeds remaining book value).'}, status=400)
            except Exception:
                return Response({'error': 'Invalid current book value.'}, status=400)
        if new_accum is not None:
            try:
                cost = Decimal(str(request.data.get('purchase_cost', request.data.get('purchaseCost', asset.purchase_cost)) or 0))
                if cost > 0 and Decimal(str(new_accum)) > cost:
                    return Response({'error': f'Accumulated depreciation cannot exceed purchase cost (₹{cost}).'}, status=400)
            except Exception:
                return Response({'error': 'Invalid accumulated depreciation.'}, status=400)
        return super().update(request, *args, **kwargs)


class AccountingDashboardMetricsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        today = timezone.now().date()

        month_keys = []
        month_map = {}
        for i in range(5, -1, -1):
            m = (today.month - i - 1) % 12 + 1
            y = today.year + ((today.month - i - 1) // 12)
            name = date(y, m, 1).strftime('%b')
            key = f"{y}-{m:02d}"
            month_keys.append((key, name))
            month_map[key] = {
                'month': name,
                'Revenue': 0.0,
                'Expense': 0.0,
                'Profit': 0.0,
                'Inflow': 0.0,
                'Outflow': 0.0,
                'NetBalance': 0.0,
            }

        sales_invoices = list(SalesInvoice.objects.all())
        for inv in sales_invoices:
            if inv.invoice_date:
                key = f"{inv.invoice_date.year}-{inv.invoice_date.month:02d}"
                if key in month_map:
                    month_map[key]['Revenue'] += float(inv.grand_total or 0.0)

        purchase_invoices = list(PurchaseInvoice.objects.all())
        for inv in purchase_invoices:
            if inv.invoice_date:
                key = f"{inv.invoice_date.year}-{inv.invoice_date.month:02d}"
                if key in month_map:
                    month_map[key]['Expense'] += float(inv.grand_total or 0.0)

        expense_entries = list(ExpenseEntry.objects.all())
        for exp in expense_entries:
            if exp.expense_date:
                key = f"{exp.expense_date.year}-{exp.expense_date.month:02d}"
                if key in month_map:
                    month_map[key]['Expense'] += float(exp.grand_total or 0.0)

        receipts = list(CustomerReceipt.objects.all())
        for r in receipts:
            if r.receipt_date:
                key = f"{r.receipt_date.year}-{r.receipt_date.month:02d}"
                if key in month_map:
                    month_map[key]['Inflow'] += float(r.amount or 0.0)

        payments = list(SupplierPayment.objects.all())
        for p in payments:
            if p.payment_date:
                key = f"{p.payment_date.year}-{p.payment_date.month:02d}"
                if key in month_map:
                    month_map[key]['Outflow'] += float(p.amount or 0.0)

        monthly_revenue_expense = []
        cash_flow = []
        for key, name in month_keys:
            data = month_map[key]
            data['Profit'] = data['Revenue'] - data['Expense']
            data['NetBalance'] = data['Inflow'] - data['Outflow']
            monthly_revenue_expense.append({
                'month': data['month'],
                'Revenue': round(data['Revenue'], 2),
                'Expense': round(data['Expense'], 2),
                'Profit': round(data['Profit'], 2),
            })
            cash_flow.append({
                'month': data['month'],
                'Inflow': round(data['Inflow'], 2),
                'Outflow': round(data['Outflow'], 2),
                'NetBalance': round(data['NetBalance'], 2),
            })

        ar_buckets = {'0-30 Days': 0.0, '31-60 Days': 0.0, '61-90 Days': 0.0, '90+ Days': 0.0}
        for inv in sales_invoices:
            outstanding = float(inv.outstanding_amount or (inv.grand_total - inv.paid_amount) or 0.0)
            if outstanding > 0 and inv.invoice_date:
                age = (today - inv.invoice_date).days
                if age <= 30:
                    ar_buckets['0-30 Days'] += outstanding
                elif age <= 60:
                    ar_buckets['31-60 Days'] += outstanding
                elif age <= 90:
                    ar_buckets['61-90 Days'] += outstanding
                else:
                    ar_buckets['90+ Days'] += outstanding

        ar_colors = {'0-30 Days': '#10B981', '31-60 Days': '#3B82F6', '61-90 Days': '#F59E0B', '90+ Days': '#EF4444'}
        ar_aging = [
            {'name': k, 'amount': round(v, 2), 'color': ar_colors[k]} for k, v in ar_buckets.items()
        ]

        ap_buckets = {'0-30 Days': 0.0, '31-60 Days': 0.0, '61-90 Days': 0.0, '90+ Days': 0.0}
        for inv in purchase_invoices:
            outstanding = float(inv.outstanding_amount or (inv.grand_total - inv.paid_amount) or 0.0)
            if outstanding > 0 and inv.invoice_date:
                age = (today - inv.invoice_date).days
                if age <= 30:
                    ap_buckets['0-30 Days'] += outstanding
                elif age <= 60:
                    ap_buckets['31-60 Days'] += outstanding
                elif age <= 90:
                    ap_buckets['61-90 Days'] += outstanding
                else:
                    ap_buckets['90+ Days'] += outstanding

        ap_aging = [
            {'name': k, 'amount': round(v, 2), 'color': ar_colors[k]} for k, v in ap_buckets.items()
        ]

        exp_categories = {}
        for exp in expense_entries:
            cat = exp.category or 'General Overhead'
            exp_categories[cat] = exp_categories.get(cat, 0.0) + float(exp.grand_total or 0.0)

        pi_total = sum(float(inv.taxable_amount or inv.grand_total or 0.0) for inv in purchase_invoices)
        if pi_total > 0:
            exp_categories['Raw Material & Components'] = exp_categories.get('Raw Material & Components', 0.0) + pi_total

        palette = ['#3B82F6', '#10B981', '#F59E0B', '#8B5CF6', '#EC4899', '#06B6D4', '#E11D48']
        expense_breakdown = [
            {'name': k, 'value': round(v, 2), 'color': palette[idx % len(palette)]}
            for idx, (k, v) in enumerate(exp_categories.items())
        ]

        return Response({
            'monthly_revenue_expense': monthly_revenue_expense,
            'cash_flow': cash_flow,
            'ar_aging': ar_aging,
            'ap_aging': ap_aging,
            'expense_breakdown': expense_breakdown,
            'total_sales_invoices': len(sales_invoices),
            'total_purchase_invoices': len(purchase_invoices),
            'total_receipts': len(receipts),
            'total_payments': len(payments),
        })


class EWayBillViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = EWayBill.objects.all().order_by('-created_at', '-id')
    serializer_class = EWayBillSerializer
    permission_classes = [permissions.IsAuthenticated]
    search_fields = ['eway_bill_no', 'invoice_number', 'delivery_challan_number', 'customer_name', 'vehicle_number', 'transporter_name']
    filterset_fields = ['status', 'customer_id', 'vehicle_number']

    def create(self, request, *args, **kwargs):
        import re
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        raw_ewb = str(data.get('eway_bill_no') or data.get('ewayBillNo') or '').strip()
        ewb_no = re.sub(r'\D', '', raw_ewb)
        if len(ewb_no) != 12:
            return Response(
                {'error': 'Enter the valid 12-digit E-Way Bill number issued by the government portal (fake/auto-generated numbers are not allowed).'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        data['id'] = data.get('id') or ewb_no
        data['eway_bill_no'] = ewb_no
        data['invoice_number'] = data.get('invoice_number') or data.get('invoiceNumber', '')
        data['delivery_challan_number'] = data.get('delivery_challan_number') or data.get('deliveryChallanNumber', '')
        data['customer_id'] = data.get('customer_id') or data.get('customerId', '')
        data['customer_name'] = data.get('customer_name') or data.get('customerName', 'Customer')
        data['customer_gstin'] = data.get('customer_gstin') or data.get('customerGstin', '')
        data['delivery_address'] = data.get('delivery_address') or data.get('deliveryAddress', '')
        data['delivery_pincode'] = data.get('delivery_pincode') or data.get('deliveryPincode', '')
        data['transporter_name'] = data.get('transporter_name') or data.get('transporterName', 'Direct Transport')
        data['transporter_id'] = data.get('transporter_id') or data.get('transporterId', '')
        data['vehicle_number'] = data.get('vehicle_number') or data.get('vehicleNumber', '')
        data['distance_km'] = int(data.get('distance_km') or data.get('distanceKm') or 100)
        data['consignment_value'] = float(data.get('consignment_value') or data.get('consignmentValue') or 0.0)
        data['status'] = data.get('status', 'Active')
        data['remarks'] = data.get('remarks', '')

        if not data.get('valid_upto'):
            days = max(1, (data['distance_km'] + 199) // 200)
            data['valid_upto'] = (timezone.now() + timedelta(days=days)).isoformat()

        existing = EWayBill.objects.filter(id=data['id']).first() or EWayBill.objects.filter(eway_bill_no=ewb_no).first()
        if existing:
            serializer = self.get_serializer(existing, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            self.perform_update(serializer)
            return Response(serializer.data, status=status.HTTP_200_OK)

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)




