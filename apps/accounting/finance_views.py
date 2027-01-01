"""REST API of the finance & control layer (see finance_models / finance_posting)."""
import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db.models import Q, Sum
from django.http import HttpResponse
from rest_framework import permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.keys import both_cases
from apps.core.softdelete import SoftDeleteViewSetMixin

from . import finance_posting as FP, posting, reports
from .finance_models import (AccountingPolicy, BankInstrument, BudgetLine, ClosingTask, ComplianceItem, FinanceLoan, GSTPayment, HSNMaster,
                             JobCostEntry, JobCostStatus, LoanEMI, Partner, PartnerTransaction, PartnershipDeed, ProfitDistribution,
                             TDSEntry, TDSSection)
from .ledger_models import Ledger, LedgerEntry, PaymentRequest
from .models import CustomerReceipt, PurchaseInvoice, SalesInvoice, SupplierPayment

dec = posting.dec
ZERO = Decimal('0')
SKIP = posting.SKIP_STATUSES


def parse_date(v, default=None):
    if not v:
        return default
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return default


def user_name(request):
    u = request.user
    return getattr(u, 'name', '') or getattr(u, 'username', '') or 'System'


# ======================================================================================= generic CRUD
def make_serializer(model, extra_read_only=()):
    meta = type('Meta', (), {'model': model, 'fields': '__all__', 'read_only_fields': list(extra_read_only)})
    return type(f'{model.__name__}Serializer', (serializers.ModelSerializer,), {'Meta': meta})


class FinanceViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    number_field = None
    number_prefix = None

    def perform_create(self, serializer):
        extra = {}
        if self.number_field and not serializer.validated_data.get(self.number_field):
            extra[self.number_field] = FP.next_no(serializer.Meta.model, self.number_field, self.number_prefix)
        if hasattr(serializer.Meta.model, 'created_by') and not serializer.validated_data.get('created_by'):
            extra['created_by'] = user_name(self.request)
        serializer.save(**extra)


def viewset(model, prefix=None, number_field=None, search=(), filters=(), read_only=(), ordering=None):
    ro = list(read_only) + ([number_field] if number_field else []) + (['created_by'] if hasattr(model, 'created_by') else [])
    ser = make_serializer(model, ro)
    attrs = {'queryset': model.objects.all().order_by(*(ordering or ['-id'])), 'serializer_class': ser, 'number_field': number_field,
             'number_prefix': prefix, 'search_fields': list(search), 'filterset_fields': list(filters)}
    return type(f'{model.__name__}ViewSet', (FinanceViewSet,), attrs)


TDSSectionViewSet = viewset(TDSSection, search=['section', 'description'], filters=['section', 'is_active'])
HSNMasterViewSet = viewset(HSNMaster, search=['code', 'description'])
PartnershipDeedViewSet = viewset(PartnershipDeed)
BudgetLineViewSet = viewset(BudgetLine, filters=['financial_year', 'month'])
ComplianceItemViewSet = viewset(ComplianceItem, search=['name', 'category'], filters=['status', 'category'], ordering=['due_date', 'name'])
BankInstrumentViewSet = viewset(BankInstrument, 'BI', 'ref_no', search=['ref_no', 'party_name', 'instrument_no'], filters=['kind', 'status'])


# ======================================================================================= partners
class PartnerViewSet(viewset(Partner, search=['name', 'pan'])):
    @action(detail=True, methods=['get'])
    def statement(self, request, pk=None):
        return Response(FP.partner_statement(self.get_object(), parse_date(request.query_params.get('from')), parse_date(request.query_params.get('to'))))

    @action(detail=False, methods=['get'])
    def summary(self, request):
        out = []
        for p in Partner.objects.filter(status='Active'):
            st = FP.partner_statement(p)
            out.append({'id': p.pk, 'name': p.name, 'capitalRatio': float(p.capital_ratio), 'profitRatio': float(p.profit_ratio), **st['balances'], 'equity': st['equity']})
        return Response({'partners': out, 'capitalRatioTotal': float(sum(p.capital_ratio for p in Partner.objects.filter(status='Active'))),
                         'profitRatioTotal': float(sum(p.profit_ratio for p in Partner.objects.filter(status='Active')))})

    def perform_create(self, serializer):
        p = serializer.save()
        FP.partner_ledgers(p)      # the partner's own ledgers exist from day one


class PartnerTransactionViewSet(viewset(PartnerTransaction, 'PTX', 'txn_no', search=['txn_no', 'narration'], filters=['partner', 'txn_type', 'status'], read_only=['approvals', 'status'])):
    NEEDS_APPROVAL = ('drawing', 'profit_withdrawal', 'settlement')

    def perform_create(self, serializer):
        t = serializer.validated_data
        extra = {'txn_no': FP.next_no(PartnerTransaction, 'txn_no', 'PTX'), 'created_by': user_name(self.request)}
        # personal withdrawals wait for approval (Maker-Checker); everything else is posted at once
        extra['status'] = 'Requested' if t.get('txn_type') in self.NEEDS_APPROVAL else 'Approved'
        serializer.save(**extra)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        t = self.get_object()
        if t.status != 'Requested':
            return Response({'error': f'This is already {t.status}.'}, status=400)
        req = FP.approval_requirements(t.amount)
        approvals, err = FP.add_approval(list(t.approvals or []), request.user, req)
        if err:
            return Response({'error': err, 'requirement': req}, status=403)
        t.approvals = approvals
        if FP.is_fully_approved(approvals, req):
            t.status = 'Approved'
        t.save()
        return Response({**self.get_serializer(t).data, 'requirement': req, 'fullyApproved': t.status == 'Approved'})

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        t = self.get_object()
        t.status = 'Rejected'
        t.save()
        return Response(self.get_serializer(t).data)


class ProfitDistributionViewSet(viewset(ProfitDistribution, 'PDI', 'dist_no', filters=['status', 'financial_year'], read_only=['approvals', 'status'])):
    @action(detail=False, methods=['post'])
    def calculate(self, request):
        """Distributable profit -> each partner's share by the profit-sharing ratio (the last partner takes the rounding)."""
        amount = dec(request.data.get('distributable') or request.data.get('amount') or 0)
        lines = FP.calculate_distribution(amount, use_capital_ratio=bool(request.data.get('useCapitalRatio')))
        return Response({'distributable': float(amount), 'lines': lines, 'total': float(sum(Decimal(str(l['amount'])) for l in lines))})

    @action(detail=False, methods=['get'], url_path='suggest')
    def suggest(self, request):
        """Net profit of the year from the books, less the remuneration / interest already booked, as a starting figure."""
        fy = request.query_params.get('fy')
        pl = reports.profit_loss(fy)
        return Response({'financialYear': pl['financial_year'], 'netProfit': pl['summary']['nett_profit']})

    def perform_create(self, serializer):
        d = serializer.validated_data
        lines = d.get('lines') or FP.calculate_distribution(d.get('distributable') or 0)
        serializer.save(dist_no=FP.next_no(ProfitDistribution, 'dist_no', 'PDI'), lines=lines, created_by=user_name(self.request))

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        d = self.get_object()
        if d.status == 'Approved':
            return Response({'error': 'Already approved and posted.'}, status=400)
        req = {'level': 3, 'label': 'Both Partners', 'roles': ['partner'], 'needed': 2}
        linked = Partner.objects.filter(status='Active').exclude(user_id='').count()
        if linked < 2:
            req = {'level': 3, 'label': 'Accounts Manager / Admin (partners are not linked to logins yet)', 'roles': ['manager'], 'needed': 1}
        approvals, err = FP.add_approval(list(d.approvals or []), request.user, req)
        if err:
            return Response({'error': err, 'requirement': req}, status=403)
        d.approvals = approvals
        if FP.is_fully_approved(approvals, req):
            d.status = 'Approved'
        d.save()
        return Response({**self.get_serializer(d).data, 'requirement': req})


# ======================================================================================= TDS
class TDSEntryViewSet(viewset(TDSEntry, 'TDS', 'entry_no', search=['entry_no', 'party_name', 'party_pan', 'challan_no'],
                              filters=['section', 'deposited', 'financial_year', 'quarter'])):
    @action(detail=False, methods=['post'])
    def calculate(self, request):
        d = request.data
        return Response(FP.calc_tds(d.get('section'), d.get('amount'), d.get('party_pan') or d.get('partyPan') or '', d.get('party_type') or 'Supplier',
                                    d.get('party_id') or d.get('partyId') or '', parse_date(d.get('date'), date.today()),
                                    d.get('is_company') if 'is_company' in d else None))

    @action(detail=False, methods=['post'])
    def deposit(self, request):
        ids = request.data.get('ids') or []
        ents = list(TDSEntry.objects.filter(pk__in=ids))
        if not request.data.get('challan_no'):
            return Response({'error': 'Challan number is required.'}, status=400)
        try:
            v, total = FP.deposit_tds(ents, request.data.get('challan_no'), parse_date(request.data.get('challan_date'), date.today()),
                                      request.data.get('bank_name') or '', user_name(request))
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        return Response({'voucherNo': v.voucher_no, 'deposited': len(ents), 'amount': float(total)})


# ======================================================================================= GST
class GSTPaymentViewSet(viewset(GSTPayment, 'GSTP', 'payment_no', filters=['period'])):
    @action(detail=False, methods=['post'])
    def settle(self, request):
        """Set off input credit against output GST for a month and pay the balance in cash (one balanced voucher)."""
        period = request.data.get('period')
        if not period or len(period) != 7:
            return Response({'error': 'period (YYYY-MM) is required.'}, status=400)
        if GSTPayment.objects.filter(period=period).exists() and not request.data.get('force'):
            return Response({'error': f'GST for {period} was already settled. Use force to settle again.'}, status=400)
        try:
            p = FP.settle_gst(period, request.data.get('bank_name') or '', request.data.get('challan_no') or '', parse_date(request.data.get('payment_date')), user_name(request))
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        return Response(self.get_serializer(p).data, status=201)


# ======================================================================================= job costing
class JobCostEntryViewSet(viewset(JobCostEntry, 'JC', 'entry_no', search=['entry_no', 'job_number', 'description'], filters=['job_number', 'kind', 'is_estimate'])):
    def perform_create(self, serializer):
        d = serializer.validated_data
        amount = d.get('amount') or (dec(d.get('quantity')) * dec(d.get('rate')))
        serializer.save(entry_no=FP.next_no(JobCostEntry, 'entry_no', 'JC'), amount=amount, created_by=user_name(self.request))

    @action(detail=False, methods=['get'], url_path='jobs')
    def jobs(self, request):
        """Every job with its cost, WIP / finished-goods / sold status and profitability."""
        names = set(JobCostEntry.objects.values_list('job_number', flat=True)) | set(SalesInvoice.objects.exclude(job_number='').values_list('job_number', flat=True))
        return Response([{**FP.job_profitability(j), 'wipValue': float(getattr(JobCostStatus.objects.filter(job_number=j).first(), 'wip_value', 0) or 0)} for j in sorted(names)])

    @action(detail=False, methods=['get'], url_path=r'job/(?P<job>[^/]+)')
    def job(self, request, job=None):
        data = FP.job_profitability(job)
        data['entries'] = self.get_serializer(JobCostEntry.objects.filter(job_number=job).order_by('entry_date', 'id'), many=True).data
        return Response(data)

    @action(detail=False, methods=['post'], url_path='complete')
    def complete(self, request):
        job = (request.data.get('job_number') or request.data.get('jobNumber') or '').strip()
        if not job or not JobCostEntry.objects.filter(job_number=job, is_estimate=False).exists():
            return Response({'error': 'This job has no actual cost yet.'}, status=400)
        st = FP.complete_job(job, parse_date(request.data.get('date'), date.today()))
        return Response({'job': job, 'status': st.status, 'finishedGoodsValue': float(st.fg_value)})

    @action(detail=False, methods=['post'], url_path='reopen')
    def reopen(self, request):
        st = FP.reopen_job((request.data.get('job_number') or request.data.get('jobNumber') or '').strip())
        return Response({'status': st.status if st else 'WIP'})


# ======================================================================================= loans
class FinanceLoanViewSet(viewset(FinanceLoan, 'LN', 'loan_no', search=['loan_no', 'lender'], filters=['loan_type', 'status'])):
    def _data(self, loan):
        emis = list(loan.emis.all())
        paid = [e for e in emis if e.paid]
        d = dict(self.get_serializer(loan).data)
        d['emis'] = [{'id': e.pk, 'seq': e.seq, 'dueDate': e.due_date.isoformat(), 'principal': float(e.principal), 'interest': float(e.interest),
                      'total': float(e.principal + e.interest), 'paid': e.paid, 'paidDate': e.paid_date.isoformat() if e.paid_date else None, 'voucherNo': e.voucher_no} for e in emis]
        d['paidPrincipal'] = float(sum(e.principal for e in paid))
        d['outstandingPrincipal'] = float(dec(loan.sanctioned_amount) - sum((e.principal for e in paid), ZERO)) if emis else float(loan.utilized_amount)
        d['nextDue'] = next((e.due_date.isoformat() for e in emis if not e.paid), None)
        return d

    def retrieve(self, request, *a, **kw):
        return Response(self._data(self.get_object()))

    def list(self, request, *a, **kw):
        return Response([self._data(l) for l in self.filter_queryset(self.get_queryset())])

    def perform_create(self, serializer):
        loan = serializer.save(loan_no=FP.next_no(FinanceLoan, 'loan_no', 'LN'))
        if loan.tenure_months:
            FP.build_schedule(loan)

    @action(detail=True, methods=['post'])
    def disburse(self, request, pk=None):
        loan = self.get_object()
        v = FP.disburse_loan(loan, request.data.get('bank_name') or '', user_name(request))
        return Response({'voucherNo': v.voucher_no})

    @action(detail=True, methods=['post'], url_path='pay-emi')
    def pay_emi(self, request, pk=None):
        loan = self.get_object()
        emi = loan.emis.filter(paid=False).order_by('seq').first() if not request.data.get('emi_id') else loan.emis.filter(pk=request.data.get('emi_id')).first()
        if not emi:
            return Response({'error': 'No unpaid EMI.'}, status=400)
        try:
            v = FP.pay_emi(emi, parse_date(request.data.get('paid_date'), date.today()), request.data.get('bank_name') or '', user_name(request))
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        return Response({'voucherNo': v.voucher_no, 'emi': emi.seq})


# ======================================================================================= advances
def open_advances():
    out = []
    for r in CustomerReceipt.objects.all():
        if r.status and r.status.lower() in SKIP:
            continue
        bal = FP.customer_advance_balance(r)
        if bal > 0:
            out.append({'kind': 'customer', 'id': r.pk, 'number': r.receipt_number, 'date': (r.receipt_date or r.date).isoformat(), 'partyId': r.customer_id,
                        'party': r.customer_name, 'amount': float(dec(r.amount or r.amount_paid)), 'balance': float(bal), 'reference': r.reference_number})
    for p in SupplierPayment.objects.all():
        if p.status and p.status.lower() in SKIP:
            continue
        bal = FP.vendor_advance_balance(p)
        if bal > 0:
            out.append({'kind': 'vendor', 'id': p.pk, 'number': p.payment_number, 'date': p.payment_date.isoformat(), 'partyId': p.supplier_id,
                        'party': p.supplier_name, 'amount': float(dec(p.amount)), 'balance': float(bal), 'reference': p.reference_number})
    return out


class AdvancesView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(open_advances())

    def post(self, request):
        d = request.data
        kind, inv_no = d.get('kind'), d.get('invoice_number') or d.get('invoiceNumber')
        try:
            if kind == 'customer':
                r = CustomerReceipt.objects.get(pk=d.get('id'))
                inv = SalesInvoice.objects.get(invoice_number=inv_no)
                if str(inv.customer_id) != str(r.customer_id) and inv.customer_name != r.customer_name:
                    return Response({'error': 'The invoice belongs to a different customer.'}, status=400)
                v = FP.adjust_customer_advance(r, inv, d.get('amount'), user_name(request))
            else:
                p = SupplierPayment.objects.get(pk=d.get('id'))
                inv = PurchaseInvoice.objects.get(invoice_number=inv_no)
                if str(inv.supplier_id) != str(p.supplier_id) and inv.supplier_name != p.supplier_name:
                    return Response({'error': 'The bill belongs to a different supplier.'}, status=400)
                v = FP.adjust_vendor_advance(p, inv, d.get('amount'), user_name(request))
        except (CustomerReceipt.DoesNotExist, SupplierPayment.DoesNotExist, SalesInvoice.DoesNotExist, PurchaseInvoice.DoesNotExist):
            return Response({'error': 'Receipt / payment or invoice not found.'}, status=404)
        except ValueError as e:
            return Response({'error': str(e)}, status=400)
        return Response({'voucherNo': v.voucher_no})


class AdvancesAutoApplyView(APIView):
    """Apply every open advance of the customer / supplier to this invoice, oldest first."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        d = request.data
        kind, inv_no = d.get('kind', 'customer'), d.get('invoice_number') or d.get('invoiceNumber')
        applied = []
        try:
            if kind == 'customer':
                inv = SalesInvoice.objects.get(invoice_number=inv_no)
                for r in CustomerReceipt.objects.filter(Q(customer_id=inv.customer_id) | Q(customer_name=inv.customer_name)).order_by('receipt_date', 'id'):
                    need = dec(inv.outstanding_amount or (dec(inv.grand_total) - dec(inv.paid_amount)))
                    bal = FP.customer_advance_balance(r)
                    if need > 0 and bal > 0:
                        amt = min(need, bal)
                        applied.append({'receipt': r.receipt_number, 'amount': float(amt), 'voucherNo': FP.adjust_customer_advance(r, inv, amt, user_name(request)).voucher_no})
                        inv.refresh_from_db()
            else:
                inv = PurchaseInvoice.objects.get(invoice_number=inv_no)
                for p in SupplierPayment.objects.filter(Q(supplier_id=inv.supplier_id) | Q(supplier_name=inv.supplier_name)).order_by('payment_date', 'id'):
                    need = dec(inv.outstanding_amount or (dec(inv.grand_total) - dec(inv.paid_amount)))
                    bal = FP.vendor_advance_balance(p)
                    if need > 0 and bal > 0:
                        amt = min(need, bal)
                        applied.append({'payment': p.payment_number, 'amount': float(amt), 'voucherNo': FP.adjust_vendor_advance(p, inv, amt, user_name(request)).voucher_no})
                        inv.refresh_from_db()
        except (SalesInvoice.DoesNotExist, PurchaseInvoice.DoesNotExist):
            return Response({'error': 'Invoice not found.'}, status=404)
        return Response({'applied': applied, 'total': float(sum(Decimal(str(a['amount'])) for a in applied))})


# ======================================================================================= policy / closing / lock
CHECKLIST = [
    ('daily', 'sales_purchase_booking', 'Sales & purchase bill booking'), ('daily', 'receipt_payment_entry', 'Receipt & payment entry'),
    ('daily', 'cash_bank_verify', 'Cash & bank verification'), ('daily', 'expense_booking', 'Expense booking'),
    ('daily', 'production_cost_posting', 'Production cost posting'), ('daily', 'payment_followup', 'Pending payment follow-up'),
    ('monthly', 'bank_reconciliation', 'Bank reconciliation'), ('monthly', 'gst_itc_reconciliation', 'GST & ITC reconciliation'),
    ('monthly', 'gst_tds_compliance', 'Applicable GST / TDS compliance'), ('monthly', 'salary_statutory_payment', 'Salary & statutory payment'),
    ('monthly', 'stock_wip_valuation', 'Stock & WIP valuation'), ('monthly', 'monthly_pl', 'Monthly Profit & Loss'),
    ('monthly', 'partner_verification', 'Partner account verification'),
    ('yearly', 'physical_stock', 'Physical stock verification'), ('yearly', 'fixed_asset_depreciation', 'Fixed asset & depreciation calculation'),
    ('yearly', 'debtor_creditor_confirmation', 'Debtor & creditor confirmation'), ('yearly', 'tax_computation_audit', 'Tax computation & applicable audit'),
    ('yearly', 'annual_gst', 'Annual GST compliance, if applicable'), ('yearly', 'partner_remuneration_profit', 'Partner remuneration & profit allocation'),
    ('yearly', 'balance_sheet_final', 'Balance Sheet finalization'), ('yearly', 'fy_closing_opening', 'Financial year closing & opening balance'),
]


class PolicyView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def data(self):
        p = AccountingPolicy.load()
        return {'lockDate': p.lock_date.isoformat() if p.lock_date else None, 'managerLimit': float(p.manager_limit), 'singlePartnerLimit': float(p.single_partner_limit),
                'companyGstin': p.company_gstin, 'companyPan': p.company_pan, 'stateCode': p.state_code, 'msmePaymentDays': p.msme_payment_days,
                'inventoryMethod': p.inventory_method}

    def get(self, request):
        return Response(self.data())

    def post(self, request):
        from apps.core.rbac_permissions import is_department_manager
        if not (is_department_manager(request.user) or request.user.is_superuser):
            return Response({'error': 'Only a manager or admin can change the accounting policy.'}, status=403)
        p = AccountingPolicy.load()
        d = request.data
        if d.get('company_gstin'):
            from .gst_tools import validate_gstin
            g = validate_gstin(d['company_gstin'])
            if not g['valid']:
                return Response({'error': f'Company GSTIN is not correct: {g["reason"]}'}, status=400)
            d = {**d, 'company_gstin': g['gstin']}
        if d.get('company_pan'):
            from .gst_tools import validate_pan
            pn = validate_pan(d['company_pan'])
            if not pn['valid']:
                return Response({'error': f'Company PAN is not correct: {pn["reason"]}'}, status=400)
            d = {**d, 'company_pan': pn['pan']}
        for src, dst, conv in (('manager_limit', 'manager_limit', dec), ('single_partner_limit', 'single_partner_limit', dec), ('company_gstin', 'company_gstin', str),
                               ('company_pan', 'company_pan', str), ('state_code', 'state_code', str), ('msme_payment_days', 'msme_payment_days', int),
                               ('inventory_method', 'inventory_method', str)):
            if src in d and d[src] not in (None, ''):
                setattr(p, dst, conv(d[src]))
        if 'lock_date' in d:
            p.lock_date = parse_date(d.get('lock_date'))
        p.updated_by = user_name(request)
        p.save()
        return Response(self.data())


class ClosingView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        ptype = request.query_params.get('type', 'monthly')
        key = request.query_params.get('period') or {'daily': date.today().isoformat(), 'monthly': date.today().strftime('%Y-%m'), 'yearly': FP.fy_code(date.today())}[ptype]
        done = {t.task_key: t for t in ClosingTask.objects.filter(period_type=ptype, period_key=key)}
        items = [{'key': k, 'label': lbl, 'done': k in done and done[k].done, 'doneBy': done[k].done_by if k in done else '',
                  'doneAt': done[k].done_at.isoformat() if k in done else None} for t, k, lbl in CHECKLIST if t == ptype]
        return Response({'type': ptype, 'period': key, 'items': items, 'completed': sum(1 for i in items if i['done']), 'total': len(items),
                         'lockDate': PolicyView().data()['lockDate']})

    def post(self, request):
        d = request.data
        action_name = d.get('action', 'toggle')
        ptype, key = d.get('type', 'monthly'), d.get('period')
        if action_name == 'toggle':
            t, _ = ClosingTask.objects.get_or_create(period_type=ptype, period_key=key, task_key=d.get('key'), defaults={'done': False})
            t.done, t.done_by = bool(d.get('done', not t.done)), user_name(request)
            t.save()
            return Response({'ok': True})
        # close a month / year: needs every task done (or force) and sets the books lock date
        pol = AccountingPolicy.load()
        pending = [lbl for tt, k, lbl in CHECKLIST if tt == ptype and not ClosingTask.objects.filter(period_type=ptype, period_key=key, task_key=k, done=True).exists()]
        if pending and not d.get('force'):
            return Response({'error': 'Complete the checklist first.', 'pending': pending}, status=400)
        if action_name == 'close':
            if ptype == 'monthly':
                y, m = int(key[:4]), int(key[5:7])
                lock = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
            else:
                lock = date(int(key[:4]) + 1, 3, 31)
            if pol.lock_date and pol.lock_date >= lock:
                return Response({'error': f'Books are already locked up to {pol.lock_date}.'}, status=400)
            pol.lock_date, pol.updated_by = lock, user_name(request)
            pol.save()
            return Response({'lockDate': lock.isoformat()})
        if action_name == 'reopen':
            from apps.core.rbac_permissions import is_department_manager
            if not (is_department_manager(request.user) or request.user.is_superuser):
                return Response({'error': 'Only a manager or admin can reopen closed books.'}, status=403)
            pol.lock_date = parse_date(d.get('lock_date'))
            pol.save()
            return Response({'lockDate': pol.lock_date.isoformat() if pol.lock_date else None})
        return Response({'error': 'Unknown action.'}, status=400)


# ----- the lock date is enforced on every accounting document, not just shown on a screen
DATE_KEYS = ('invoice_date', 'receipt_date', 'payment_date', 'expense_date', 'journal_date', 'voucher_date', 'contra_date', 'credit_note_date',
             'debit_note_date', 'txn_date', 'entry_date', 'distribution_date', 'date')


def _doc_date(source):
    get = source.get if isinstance(source, dict) else (lambda k: getattr(source, k, None))
    for k in DATE_KEYS:
        v = get(k)
        if v:
            return parse_date(v) if not isinstance(v, date) else v
    return None


def install_lock_guard(view_classes):
    def guard_create(orig):
        def create(self, request, *a, **kw):
            lock = AccountingPolicy.load().lock_date
            d = _doc_date(request.data) if isinstance(request.data, dict) else None
            if lock and d and d <= lock:
                return Response({'error': f'Books are closed up to {lock.isoformat()}. A new entry dated {d.isoformat()} is not allowed.', 'code': 'BOOKS_LOCKED'}, status=400)
            return orig(self, request, *a, **kw)
        return create

    def guard_change(orig):
        def change(self, request, *a, **kw):
            lock = AccountingPolicy.load().lock_date
            if lock:
                try:
                    obj = self.get_object()
                    d = _doc_date(obj)
                    if d and d <= lock and not (request.method == 'PATCH' and set(request.data.keys()) <= {'status', 'payment_status', 'approved_by'}):
                        return Response({'error': f'Books are closed up to {lock.isoformat()}. This entry (dated {d.isoformat()}) cannot be changed or deleted; use a reversal entry dated after the lock.', 'code': 'BOOKS_LOCKED'}, status=400)
                except Exception:
                    pass
            return orig(self, request, *a, **kw)
        return change

    for vc in view_classes:
        if getattr(vc, '_lock_guarded', False):
            continue
        for name in ('update', 'partial_update', 'destroy'):
            if hasattr(vc, name):
                setattr(vc, name, guard_change(getattr(vc, name)))
        if hasattr(vc, 'create'):
            vc.create = guard_create(vc.create)
        vc._lock_guarded = True


# ======================================================================================= reports
def month_end(period):
    y, m = int(period[:4]), int(period[5:7])
    return date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)


def _items(inv):
    return both_cases(inv.items if isinstance(inv.items, list) else [])


def _purchase_gst_values(i):
    """Return (taxable, cgst, sgst, igst, total) for a PurchaseInvoice, recovering split tax for older bills where cgst/sgst/igst were stored as 0."""
    taxable = dec(i.taxable_amount or getattr(i, 'subtotal', 0))
    cgst = dec(i.cgst_amount)
    sgst = dec(i.sgst_amount)
    igst = dec(i.igst_amount)
    total = dec(i.grand_total)
    if cgst + sgst + igst <= 0:
        # Try item-level split first
        items = _items(i)
        ic = sum((dec(it.get('cgstAmount') or it.get('cgst')) for it in items if isinstance(it, dict)), ZERO)
        isg = sum((dec(it.get('sgstAmount') or it.get('sgst')) for it in items if isinstance(it, dict)), ZERO)
        iig = sum((dec(it.get('igstAmount') or it.get('igst')) for it in items if isinstance(it, dict)), ZERO)
        if ic + isg + iig > 0:
            cgst, sgst, igst = ic, isg, iig
        else:
            item_tax = sum((dec(it.get('taxAmount') or it.get('gstAmount')) for it in items if isinstance(it, dict)), ZERO)
            diff_tax = (total - taxable) if (total > taxable > 0) else ZERO
            tot_tax = dec(getattr(i, 'tax_amount', 0) or getattr(i, 'tax_total', 0)) or item_tax or diff_tax
            if tot_tax > 0:
                gstin = str(i.supplier_gstin or '').strip()
                interstate = len(gstin) >= 2 and gstin[:2].isdigit() and gstin[:2] != '24'
                if interstate:
                    igst = tot_tax
                else:
                    half = (tot_tax / 2).quantize(Decimal('0.01'))
                    cgst, sgst = half, tot_tax - half
    if taxable <= 0 and total > (cgst + sgst + igst):
        taxable = total - (cgst + sgst + igst)
    return float(taxable), float(cgst), float(sgst), float(igst), float(total)


def gst_registers(period):
    y, m = int(period[:4]), int(period[5:7])
    first, last = date(y, m, 1), month_end(period)
    sales = [i for i in SalesInvoice.objects.filter(invoice_date__gte=first, invoice_date__lte=last) if (i.status or '').lower() not in SKIP]
    purch = [i for i in PurchaseInvoice.objects.filter(invoice_date__gte=first, invoice_date__lte=last) if (i.status or '').lower() not in SKIP]
    out_rows = [{'invoiceNo': i.invoice_number, 'date': i.invoice_date.isoformat(), 'party': i.customer_name, 'gstin': i.customer_gstin or '', 'placeOfSupply': i.place_of_supply,
                 'taxable': float(dec(i.taxable_amount or i.subtotal)), 'cgst': float(dec(i.cgst_amount or i.cgst_total)), 'sgst': float(dec(i.sgst_amount or i.sgst_total)),
                 'igst': float(dec(i.igst_amount or i.igst_total)), 'total': float(dec(i.grand_total)), 'type': 'B2B' if (i.customer_gstin or '').strip() else 'B2C', 'items': _items(i)}
                for i in sales]
    in_rows = []
    for i in purch:
        taxable, cgst, sgst, igst, total = _purchase_gst_values(i)
        in_rows.append({'invoiceNo': i.invoice_number, 'vendorInvoice': i.vendor_invoice_number, 'date': i.invoice_date.isoformat(),
                        'party': i.supplier_name, 'gstin': i.supplier_gstin or '',
                        'taxable': taxable, 'cgst': cgst, 'sgst': sgst, 'igst': igst,
                        'total': total, 'itcEligible': True})
    return out_rows, in_rows


def hsn_summary(rows):
    out = {}
    for r in rows:
        for it in r['items'] or [{}]:
            code = str(it.get('hsnSac') or it.get('hsnCode') or it.get('hsn') or 'NA')
            line = Decimal(str(it.get('quantity') or 1)) * Decimal(str(it.get('unitPrice') or it.get('rate') or 0)) if it else ZERO
            o = out.setdefault(code, {'hsn': code, 'qty': 0.0, 'taxable': 0.0})
            o['qty'] += float(it.get('quantity') or 0) if it else 0
            o['taxable'] += float(line) if it else float(r['taxable'])
    return sorted(out.values(), key=lambda x: x['hsn'])


def sum_rows(rows, keys=('taxable', 'cgst', 'sgst', 'igst', 'total')):
    return {k: round(sum(r[k] for r in rows), 2) for k in keys}


class FinanceReportView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, kind):
        fn = getattr(self, 'r_' + kind.replace('-', '_'), None)
        if not fn:
            return Response({'error': 'Unknown report'}, status=404)
        resp = fn(request)
        if request.query_params.get('format') == 'csv' and isinstance(resp.data, dict) and 'rows' in resp.data:
            rows = resp.data['rows']
            buf = io.StringIO()
            if rows:
                w = csv.DictWriter(buf, fieldnames=[k for k in rows[0].keys() if k != 'items'], extrasaction='ignore')
                w.writeheader()
                w.writerows(rows)
            out = HttpResponse(buf.getvalue(), content_type='text/csv')
            out['Content-Disposition'] = f'attachment; filename="{kind}.csv"'
            return out
        return resp

    # ---- GST
    def r_gst_summary(self, request):
        period = request.query_params.get('period') or date.today().strftime('%Y-%m')
        out_rows, in_rows = gst_registers(period)
        o, i = sum_rows(out_rows), sum_rows(in_rows)
        # credit notes / debit notes of the month reduce output / input tax
        from .models import CreditNote, DebitNote
        first, last = date(int(period[:4]), int(period[5:7]), 1), month_end(period)
        cn = [n for n in CreditNote.objects.filter(credit_note_date__gte=first, credit_note_date__lte=last) if (n.status or '').lower() not in SKIP]
        dn = [n for n in DebitNote.objects.filter(debit_note_date__gte=first, debit_note_date__lte=last) if (n.status or '').lower() not in SKIP]
        cn_tax = float(sum((dec(n.tax_amount) for n in cn), ZERO))
        dn_tax = float(sum((dec(n.tax_amount) for n in dn), ZERO))
        out_bal, in_bal = FP.gst_ledger_balances(month_end(period))
        used, cash = FP.gst_setoff(out_bal, in_bal)
        liability = o['cgst'] + o['sgst'] + o['igst'] - cn_tax
        itc = i['cgst'] + i['sgst'] + i['igst'] - dn_tax
        return Response({
            'period': period, 'outputGst': {**o, 'creditNoteTax': cn_tax, 'net': round(liability, 2)}, 'inputGst': {**i, 'debitNoteTax': dn_tax, 'net': round(itc, 2)},
            'netPayable': round(liability - itc, 2),
            'cgstPayable': round(o['cgst'] - i['cgst'], 2), 'sgstPayable': round(o['sgst'] - i['sgst'], 2),
            'ledgerPosition': {'output': {k: float(v) for k, v in out_bal.items()}, 'input': {k: float(v) for k, v in in_bal.items()},
                               'creditUsed': {k: float(v) for k, v in used.items()}, 'cashPayable': {k: float(v) for k, v in cash.items()},
                               'cashTotal': float(sum(cash.values(), ZERO))},
            'settled': GSTPayment.objects.filter(period=period).exists(), 'invoices': {'sales': len(out_rows), 'purchase': len(in_rows)},
            'transactionTypes': [{'route': 'Gujarat to Gujarat', 'tax': 'CGST + SGST'}, {'route': 'Gujarat to other state', 'tax': 'IGST'},
                                 {'route': 'Export', 'tax': 'Zero-rated (conditions apply)'}, {'route': 'Import', 'tax': 'IGST + customs duties'}]})

    def r_gst_output_register(self, request):
        rows, _ = gst_registers(request.query_params.get('period') or date.today().strftime('%Y-%m'))
        return Response({'rows': [{k: v for k, v in r.items() if k != 'items'} for r in rows], 'totals': sum_rows(rows)})

    def r_gst_input_register(self, request):
        _, rows = gst_registers(request.query_params.get('period') or date.today().strftime('%Y-%m'))
        return Response({'rows': rows, 'totals': sum_rows(rows)})

    def r_gstr1(self, request):
        period = request.query_params.get('period') or date.today().strftime('%Y-%m')
        rows, _ = gst_registers(period)
        pol = AccountingPolicy.load()
        b2b = [r for r in rows if r['type'] == 'B2B']
        b2c = [r for r in rows if r['type'] == 'B2C']
        return Response({'gstin': pol.company_gstin, 'period': period, 'b2b': [{k: v for k, v in r.items() if k != 'items'} for r in b2b],
                         'b2c': [{k: v for k, v in r.items() if k != 'items'} for r in b2c], 'hsn': hsn_summary(rows), 'totals': sum_rows(rows),
                         'b2bTotals': sum_rows(b2b), 'b2cTotals': sum_rows(b2c)})

    def r_gstr3b(self, request):
        s = self.r_gst_summary(request).data
        _, inp = gst_registers(s['period'])
        return Response({'period': s['period'], 'table31': {'outwardTaxable': s['outputGst']['taxable'], 'igst': s['outputGst']['igst'], 'cgst': s['outputGst']['cgst'], 'sgst': s['outputGst']['sgst']},
                         'table4': {'itcAvailable': {'igst': s['inputGst']['igst'], 'cgst': s['inputGst']['cgst'], 'sgst': s['inputGst']['sgst']}, 'itcReversed': s['inputGst']['debitNoteTax']},
                         'table6': {'cashPayable': s['ledgerPosition']['cashPayable'], 'creditUsed': s['ledgerPosition']['creditUsed']}, 'netPayable': s['netPayable'],
                         'note': 'Figures come from the ledger. File on the GST portal after your CA verifies them.'})

    def r_gst_payments(self, request):
        return Response({'rows': [{'paymentNo': p.payment_no, 'period': p.period, 'date': p.payment_date.isoformat(), 'cash': float(p.cash_paid), 'itcUsed': float(p.itc_cgst + p.itc_sgst + p.itc_igst),
                                   'challan': p.challan_no, 'bank': p.bank_name} for p in GSTPayment.objects.all()]})

    # ---- TDS
    def r_tds_register(self, request):
        qs = TDSEntry.objects.all()
        for k, f in (('fy', 'financial_year'), ('quarter', 'quarter'), ('section', 'section')):
            if request.query_params.get(k):
                qs = qs.filter(**{f: request.query_params[k]})
        if request.query_params.get('deposited') in ('true', 'false'):
            qs = qs.filter(deposited=request.query_params['deposited'] == 'true')
        rows = []
        for e in qs:
            base_d, tds_d, rate_d = dec(e.base_amount), dec(e.tds_amount), dec(e.rate)
            if base_d > 0 and tds_d > 0:
                exp = (base_d * rate_d / Decimal('100')).quantize(Decimal('0.01'))
                if rate_d <= 0 or abs(exp - tds_d) > max(Decimal('2'), tds_d * Decimal('0.25')):
                    rate_d = (tds_d * Decimal('100') / base_d).quantize(Decimal('0.01'))
            rows.append({'entryNo': e.entry_no, 'date': e.entry_date.isoformat(), 'section': e.section, 'party': e.party_name, 'pan': e.party_pan, 'base': float(base_d), 'rate': float(rate_d),
                         'tds': float(tds_d), 'source': f'{e.source_type} {e.source_ref}', 'quarter': e.quarter, 'fy': e.financial_year, 'deposited': e.deposited, 'challan': e.challan_no, 'id': e.pk})
        payable = LedgerEntry.objects.filter(ledger__name__iexact='TDS Payable').aggregate(d=Sum('debit'), c=Sum('credit'))
        return Response({'rows': rows, 'totals': {'tds': round(sum(r['tds'] for r in rows), 2), 'deposited': round(sum(r['tds'] for r in rows if r['deposited']), 2),
                                                    'pending': round(sum(r['tds'] for r in rows if not r['deposited']), 2)},
                         'ledgerBalance': float((payable['c'] or ZERO) - (payable['d'] or ZERO))})

    def r_tds_quarterly(self, request):
        fy = request.query_params.get('fy') or FP.fy_code(date.today())
        q = request.query_params.get('quarter') or FP.quarter_of(date.today())
        ents = TDSEntry.objects.filter(financial_year=fy, quarter=q)
        by = {}
        for e in ents:
            k = (e.section, e.party_name, e.party_pan)
            o = by.setdefault(k, {'section': e.section, 'party': e.party_name, 'pan': e.party_pan, 'base': 0.0, 'tds': 0.0, 'deposited': 0.0, 'entries': 0})
            o['base'] += float(e.base_amount); o['tds'] += float(e.tds_amount); o['entries'] += 1
            o['deposited'] += float(e.tds_amount) if e.deposited else 0
        rows = sorted(by.values(), key=lambda r: (r['section'], r['party']))
        return Response({'fy': fy, 'quarter': q, 'rows': rows, 'totals': {'base': round(sum(r['base'] for r in rows), 2), 'tds': round(sum(r['tds'] for r in rows), 2),
                         'deposited': round(sum(r['deposited'] for r in rows), 2)}, 'form16a': 'Party-wise rows above are the data for Form 16A / 26Q.'})

    # ---- aging
    def r_aging(self, request):
        kind = request.query_params.get('type', 'customer')
        today = parse_date(request.query_params.get('as_on'), date.today())
        policy = AccountingPolicy.load()
        rows, buckets = [], {'0-30': ZERO, '31-60': ZERO, '61-90': ZERO, '90+': ZERO}
        if kind == 'customer':
            qs = [(i, i.customer_name, i.customer_id, i.invoice_number, i.invoice_date, i.due_date, i.grand_total, i.paid_amount) for i in SalesInvoice.objects.all() if (i.status or '').lower() not in SKIP]
        else:
            qs = [(i, i.supplier_name, i.supplier_id, i.invoice_number, i.invoice_date, i.due_date, i.grand_total, i.paid_amount) for i in PurchaseInvoice.objects.all() if (i.status or '').lower() not in SKIP]
        from apps.purchase.models import Supplier
        msme = {s.pk for s in Supplier.objects.filter(msme_registered=True)} if kind != 'customer' else set()
        for inv, party, pid, no, inv_date, due, total, paid in qs:
            out = dec(total) - dec(paid)
            if out <= 0:
                continue
            ref = due or inv_date
            days = (today - ref).days
            b = '0-30' if days <= 30 else '31-60' if days <= 60 else '61-90' if days <= 90 else '90+'
            buckets[b] += out
            row = {'invoiceNo': no, 'party': party, 'partyId': pid, 'invoiceDate': inv_date.isoformat(), 'dueDate': ref.isoformat(), 'amount': float(dec(total)), 'outstanding': float(out),
                   'daysOverdue': max(0, days), 'bucket': b if days > 0 else 'Not due'}
            if kind != 'customer':
                row['msme'] = pid in msme
                limit = inv_date + timedelta(days=policy.msme_payment_days)
                row['msmeDueDate'] = limit.isoformat() if row['msme'] else ''
                row['msmeOverdue'] = bool(row['msme'] and today > limit)
            rows.append(row)
        rows.sort(key=lambda r: -r['daysOverdue'])
        return Response({'type': kind, 'asOn': today.isoformat(), 'rows': rows, 'buckets': {k: float(v) for k, v in buckets.items()}, 'total': float(sum(buckets.values(), ZERO))})

    # ---- manufacturing
    def r_job_profitability(self, request):
        names = set(JobCostEntry.objects.values_list('job_number', flat=True)) | set(SalesInvoice.objects.exclude(job_number='').values_list('job_number', flat=True))
        rows = [FP.job_profitability(j) for j in sorted(names)]
        return Response({'rows': [{k: v for k, v in r.items() if k not in ('heads', 'invoices')} for r in rows], 'details': {r['job']: r for r in rows}})

    def r_wip(self, request):
        rows = [{'job': s.job_number, 'status': s.status, 'wip': float(s.wip_value if s.status == 'WIP' else 0), 'finishedGoods': float(s.fg_value if s.status == 'Completed' else 0),
                 'cogs': float(s.cogs_value)} for s in JobCostStatus.objects.all()]
        return Response({'rows': rows, 'totals': {'wip': round(sum(r['wip'] for r in rows), 2), 'finishedGoods': round(sum(r['finishedGoods'] for r in rows), 2), 'cogs': round(sum(r['cogs'] for r in rows), 2)}})

    # ---- ledger books
    def _book(self, request, ledger_filter):
        d_from, d_to = parse_date(request.query_params.get('from')), parse_date(request.query_params.get('to'))
        leds = Ledger.objects.filter(ledger_filter)
        qs = LedgerEntry.objects.filter(ledger__in=leds).select_related('ledger')
        opening = sum((l.signed_opening for l in leds), ZERO)
        if d_from:
            a = qs.filter(voucher_date__lt=d_from).aggregate(d=Sum('debit'), c=Sum('credit'))
            opening += (a['d'] or ZERO) - (a['c'] or ZERO)
            qs = qs.filter(voucher_date__gte=d_from)
        if d_to:
            qs = qs.filter(voucher_date__lte=d_to)
        run, rows = opening, []
        for e in qs.order_by('voucher_date', 'id'):
            run += e.debit - e.credit
            rows.append({'date': e.voucher_date.isoformat(), 'voucherNo': e.voucher_no, 'type': e.voucher_type, 'ledger': e.ledger.name, 'narration': e.narration,
                         'receipt': float(e.debit), 'payment': float(e.credit), 'balance': float(run)})
        return Response({'opening': float(opening), 'closing': float(run), 'rows': rows})

    def r_cash_book(self, request):
        return self._book(request, Q(group__name='Cash-in-hand'))

    def r_bank_book(self, request):
        return self._book(request, Q(group__name='Bank Accounts'))

    # ---- budget / cash flow
    def r_budget_vs_actual(self, request):
        fy = request.query_params.get('fy') or FP.fy_code(date.today())
        d_from, d_to = date(int(fy[:4]), 4, 1), date(int(fy[:4]) + 1, 3, 31)
        month = int(request.query_params.get('month') or 0)
        rows = []
        for head in sorted(set(BudgetLine.objects.filter(financial_year=fy).values_list('head', flat=True))):
            lines = BudgetLine.objects.filter(financial_year=fy, head=head)
            budget = sum((b.budget_amount for b in lines if (not month or b.month in (0, month))), ZERO)
            leds = Ledger.objects.filter(Q(name__iexact=head) | Q(group__name__iexact=head))
            qs = LedgerEntry.objects.filter(ledger__in=leds, voucher_date__gte=d_from, voucher_date__lte=d_to)
            if month:
                qs = qs.filter(voucher_date__month=month)
            a = qs.aggregate(d=Sum('debit'), c=Sum('credit'))
            nature = leds.first().group.nature if leds.first() else ''
            income = nature in ('Sales', 'DirectIncome', 'IndirectIncome')
            actual = (a['c'] or ZERO) - (a['d'] or ZERO) if income else (a['d'] or ZERO) - (a['c'] or ZERO)
            rows.append({'head': head, 'type': 'Income' if income else 'Expense', 'budget': float(budget), 'actual': float(actual), 'variance': float(actual - budget),
                         'usedPercent': float((actual / budget * 100).quantize(Decimal('0.1'))) if budget else 0.0})
        return Response({'fy': fy, 'month': month, 'rows': rows})

    def r_cashflow_forecast(self, request):
        """Expected receipts (customer dues) and payments (bills, EMIs, TDS / GST due) month by month."""
        months = int(request.query_params.get('months') or 6)
        today = date.today()
        keys = []
        for k in range(months):
            m0 = today.month - 1 + k
            keys.append(f'{today.year + m0 // 12}-{m0 % 12 + 1:02d}')
        rec = {k: ZERO for k in keys}; pay = {k: ZERO for k in keys}
        for i in SalesInvoice.objects.all():
            if (i.status or '').lower() in SKIP:
                continue
            out = dec(i.grand_total) - dec(i.paid_amount)
            if out > 0:
                k = max((i.due_date or today), today).strftime('%Y-%m')
                if k in rec:
                    rec[k] += out
        for i in PurchaseInvoice.objects.all():
            if (i.status or '').lower() in SKIP:
                continue
            out = dec(i.grand_total) - dec(i.paid_amount)
            if out > 0:
                k = max((i.due_date or today), today).strftime('%Y-%m')
                if k in pay:
                    pay[k] += out
        for e in LoanEMI.objects.filter(paid=False):
            k = max(e.due_date, today).strftime('%Y-%m')
            if k in pay:
                pay[k] += e.principal + e.interest
        for r in PaymentRequest.objects.filter(status__in=['Pending', 'Approved']):
            k = max((r.due_date or today), today).strftime('%Y-%m')
            if k in pay:
                pay[k] += r.amount - r.paid_amount
        bank = sum((ledger_bal for ledger_bal in [FP.ledger_closing(l) for l in Ledger.objects.filter(group__name__in=['Bank Accounts', 'Cash-in-hand'])]), ZERO)
        run, rows = bank, []
        for k in keys:
            run += rec[k] - pay[k]
            rows.append({'month': k, 'receipts': float(rec[k]), 'payments': float(pay[k]), 'net': float(rec[k] - pay[k]), 'closing': float(run)})
        return Response({'openingBalance': float(bank), 'rows': rows})

    # ---- three-way match
    def r_three_way_match(self, request):
        no = request.query_params.get('invoice')
        inv = PurchaseInvoice.objects.filter(Q(invoice_number=no) | Q(id=no)).first()
        if not inv:
            return Response({'error': 'Purchase bill not found.'}, status=404)
        from apps.purchase.models import PurchaseOrder
        from apps.store.models import GoodsReceiptNote
        po = PurchaseOrder.objects.filter(Q(po_number=inv.po_number) | Q(id=inv.po_number)).first() if inv.po_number else None
        grns = list(GoodsReceiptNote.objects.filter(Q(grn_number=inv.grn_number) | Q(po_number=inv.po_number))) if (inv.grn_number or inv.po_number) else []

        def val(items, qk, rk):
            return sum(float(it.get(qk) or it.get('quantity') or 0) * float(it.get(rk) or it.get('rate') or 0) for it in both_cases(items or []))
        po_total = float(po.sub_total or 0) if po else None
        grn_total = sum(val(g.items, 'acceptedQuantity', 'unitPrice') for g in grns) if grns else None
        bill_total = float(dec(inv.taxable_amount))
        tol = lambda a, b: a is None or b is None or abs(a - b) <= max(1.0, abs(b) * 0.01)
        checks = {'poVsBill': tol(po_total, bill_total), 'grnVsBill': tol(grn_total, bill_total), 'poVsGrn': tol(po_total, grn_total)}
        return Response({'invoice': inv.invoice_number, 'po': po.po_number if po else None, 'grn': [g.grn_number for g in grns], 'poTotal': po_total, 'grnTotal': grn_total,
                         'billTotal': bill_total, 'checks': checks, 'matched': all(checks.values()) and po is not None and bool(grns),
                         'note': 'Tolerance 1%. Missing PO or GRN means the bill cannot be fully matched.'})

    # ---- partners
    def r_partner_summary(self, request):
        return Response({'partners': [{'name': p.name, **FP.partner_statement(p)['balances']} for p in Partner.objects.filter(status='Active')]})

    # ---- compliance
    def r_compliance_due(self, request):
        today = date.today()
        rows = []
        for c in ComplianceItem.objects.filter(applicable=True).exclude(status__in=['Filed', 'Not applicable']):
            if not c.due_date:
                continue
            days = (c.due_date - today).days
            rows.append({'id': c.pk, 'name': c.name, 'category': c.category, 'dueDate': c.due_date.isoformat(), 'daysLeft': days, 'overdue': days < 0, 'dueSoon': 0 <= days <= c.reminder_days})
        rows.sort(key=lambda r: r['daysLeft'])
        return Response({'rows': rows, 'overdue': sum(1 for r in rows if r['overdue']), 'dueSoon': sum(1 for r in rows if r['dueSoon'])})

    # ---- one call for the Accounts dashboard
    def r_dashboard(self, request):
        today = date.today()
        gst = self.r_gst_summary(request).data
        aging_c = self.r_aging(type('R', (), {'query_params': {'type': 'customer'}})()).data
        aging_s = self.r_aging(type('R', (), {'query_params': {'type': 'supplier'}})()).data
        tds = self.r_tds_register(type('R', (), {'query_params': {'deposited': 'false'}})()).data
        wip = self.r_wip(request).data
        comp = self.r_compliance_due(request).data
        bank = sum((FP.ledger_closing(l) for l in Ledger.objects.filter(group__name__in=['Bank Accounts', 'Cash-in-hand'])), ZERO)
        pend = PaymentRequest.objects.filter(status__in=['Pending'])
        emis = LoanEMI.objects.filter(paid=False, due_date__lte=today + timedelta(days=30)).order_by('due_date')
        partners = PartnerViewSet().summary(request).data
        return Response({'bankAndCash': float(bank), 'receivable': aging_c['total'], 'payable': aging_s['total'], 'receivableAging': aging_c['buckets'], 'payableAging': aging_s['buckets'],
                         'gstPayable': gst['ledgerPosition']['cashTotal'], 'gstPeriod': gst['period'], 'tdsPending': tds['totals']['pending'], 'wipValue': wip['totals']['wip'],
                         'finishedGoodsValue': wip['totals']['finishedGoods'], 'pendingApprovals': {'count': pend.count(), 'amount': float(sum((r.amount for r in pend), ZERO))},
                         'overdueCustomer': sum(1 for r in aging_c['rows'] if r['daysOverdue'] > 0), 'emiDue': [{'loan': e.loan.loan_no, 'dueDate': e.due_date.isoformat(), 'amount': float(e.principal + e.interest)} for e in emis[:5]],
                         'complianceDue': comp['dueSoon'] + comp['overdue'], 'partners': partners['partners'],
                         'msmeOverdue': sum(1 for r in aging_s['rows'] if r.get('msmeOverdue'))})


def seed_finance():
    """Default masters (idempotent): TDS sections, HSN / SAC codes, compliance register. Rates are editable data - verify with your CA."""
    made = {'tds': 0, 'hsn': 0, 'compliance': 0}
    eff = date(2024, 4, 1)
    tds = [('192', 'Salary (slab rates - computed in Payroll)', 'Employee', 0, 0, 0, 0, 0), ('194A', 'Interest other than securities', 'Supplier', 10, 10, 20, 0, 10000),
           ('194C', 'Contractor / job work payment', 'Supplier', 1, 2, 20, 30000, 100000), ('194H', 'Commission & brokerage', 'Supplier', 2, 2, 20, 0, 20000),
           ('194I', 'Rent', 'Supplier', 10, 10, 20, 0, 240000), ('194J', 'Professional & technical fees', 'Supplier', 10, 10, 20, 0, 30000),
           ('194Q', 'Purchase of goods (above limit)', 'Supplier', 0.1, 0.1, 5, 0, 5000000), ('194T', 'Partner remuneration & interest', 'Partner', 10, 10, 20, 0, 20000)]
    for sec, desc, ap, ri, rc, rn, st, an in tds:
        _, new = TDSSection.objects.get_or_create(section=sec, effective_from=eff, defaults=dict(
            description=desc, applies_to=ap, rate_individual=ri, rate_company=rc, rate_no_pan=rn, single_threshold=st, annual_threshold=an,
            remarks='Indicative rate/threshold - verify with your CA before use'))
        made['tds'] += int(new)
    for code, desc, kind in [('7219', 'Stainless steel flat-rolled products', 'Goods'), ('7308', 'Structures and parts of structures (iron / steel)', 'Goods'),
                             ('8419', 'Machinery for processing / reactors / heat exchangers', 'Goods'), ('8479', 'Machines having individual functions', 'Goods'),
                             ('7326', 'Other articles of iron or steel', 'Goods'), ('9988', 'Manufacturing services (job work)', 'SAC'),
                             ('9987', 'Maintenance and repair services', 'SAC'), ('9983', 'Other professional, technical services', 'SAC')]:
        _, new = HSNMaster.objects.get_or_create(code=code, defaults=dict(description=desc, kind=kind, gst_rate=18))
        made['hsn'] += int(new)
    for name, cat, freq in [('MSME vendor payments (Section 43B(h))', 'MSME', 'Monthly'), ('Udyam registration', 'Registration', 'One-time'),
                            ('Factory licence renewal', 'Licence', 'Yearly'), ('Professional tax registration & payment', 'Labour', 'Monthly'),
                            ('PF & ESIC contribution and returns', 'Labour', 'Monthly'), ('Labour compliance registers & returns', 'Labour', 'Half-yearly'),
                            ('Pollution control (GPCB) consent & renewal', 'Environment', 'Yearly'), ('Insurance - machinery, factory, employees', 'Insurance', 'Yearly'),
                            ('Tax audit (if applicable)', 'Tax', 'Yearly'), ('Partnership deed registration & amendments', 'Registration', 'As needed'),
                            ('GSTR-1 filing', 'GST', 'Monthly'), ('GSTR-3B filing & payment', 'GST', 'Monthly'), ('TDS deposit & quarterly return', 'TDS', 'Quarterly'),
                            ('Advance tax instalment', 'Tax', 'Quarterly'), ('Income tax return (firm)', 'Tax', 'Yearly')]:
        _, new = ComplianceItem.objects.get_or_create(name=name, defaults=dict(category=cat, frequency=freq, authority='', status='Pending'))
        made['compliance'] += int(new)
    AccountingPolicy.load()
    return made
