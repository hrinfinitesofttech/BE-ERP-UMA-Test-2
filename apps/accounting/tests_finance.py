"""The accounts flow of the plan, with its own numbers: advance -> invoice -> adjustment -> receipt, purchase + GST + TDS,
job costing (WIP -> FG -> COGS), partners, approvals, closing / lock date, loans, aging."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from apps.accounting import finance_posting as FP, posting, reports
from apps.accounting.finance_models import JobCostStatus, Partner, TDSEntry
from apps.accounting.ledger_models import Ledger, LedgerEntry
from apps.accounting.models import CustomerReceipt, PurchaseInvoice, SalesInvoice, SupplierPayment

U = get_user_model()
TODAY = date(2026, 12, 10)


def bal(name, credit_normal=False):
    led = Ledger.objects.filter(name__iexact=name).first()
    return FP.ledger_closing(led, credit_normal=credit_normal) if led else D('0')


class AccountsFlowBase(APITestCase):
    def setUp(self):
        posting.seed_master()
        self.admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c', first_name='Boss')
        self.c = APIClient()
        self.c.force_authenticate(self.admin)

    def assert_books_balance(self):
        tb = reports.trial_balance()
        self.assertTrue(tb['is_balanced'], tb['difference'])
        by = {}
        for e in LedgerEntry.objects.all():
            k = (e.voucher_type, e.voucher_no)
            by[k] = by.get(k, D('0')) + e.debit - e.credit
        self.assertEqual([k for k, v in by.items() if v != 0], [], 'every voucher must balance')

    def sales_invoice(self, no='SINV-T-1', taxable=1000000, job='', status='Approved', day=TODAY):
        tax = D(taxable) * D('0.18')
        return SalesInvoice.objects.create(id=no, invoice_number=no, invoice_date=day, due_date=day, customer_id='C1', customer_name='Shree Ganesh Pharma',
                                           taxable_amount=taxable, subtotal=taxable, cgst_amount=tax / 2, sgst_amount=tax / 2, tax_total=tax,
                                           grand_total=D(taxable) + tax, outstanding_amount=D(taxable) + tax, job_number=job, status=status)

    def purchase_invoice(self, no='PINV-T-1', taxable=400000, day=TODAY, status='Approved'):
        tax = D(taxable) * D('0.18')
        return PurchaseInvoice.objects.create(id=no, invoice_number=no, vendor_invoice_number='V-1', invoice_date=day, due_date=day, supplier_id='S1',
                                              supplier_name='Jindal Stainless', taxable_amount=taxable, cgst_amount=tax / 2, sgst_amount=tax / 2,
                                              grand_total=D(taxable) + tax, outstanding_amount=D(taxable) + tax, status=status)


class SalesCycleTests(AccountsFlowBase):
    def test_advance_invoice_adjustment_final_payment(self):
        # 1. advance Rs 3,00,000 -> Dr Bank, Cr Customer Advance (a liability, not a sale)
        adv = CustomerReceipt.objects.create(id='R1', receipt_number='RCT-1', receipt_date=TODAY, customer_id='C1', customer_name='Shree Ganesh Pharma',
                                             sales_invoice_number='Direct Advance Payment', amount=300000, amount_paid=300000, payment_mode='Bank Transfer')
        self.assertEqual(bal('Customer Advance', credit_normal=True), D('300000'))
        self.assertEqual(bal('Shree Ganesh Pharma'), D('0'))
        # 2. tax invoice 10,00,000 + 18% = 11,80,000
        inv = self.sales_invoice()
        self.assertEqual(bal('Shree Ganesh Pharma'), D('1180000'))
        self.assertEqual(bal('CGST Output', True) + bal('SGST Output', True), D('180000'))
        # 3. adjust the advance against the invoice
        r = self.c.post('/api/accounting/advances/', {'kind': 'customer', 'id': 'R1', 'invoiceNumber': 'SINV-T-1', 'amount': 300000}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(bal('Customer Advance', True), D('0'))
        self.assertEqual(bal('Shree Ganesh Pharma'), D('880000'))
        inv.refresh_from_db()
        self.assertEqual((inv.paid_amount, inv.outstanding_amount, inv.payment_status), (D('300000'), D('880000'), 'Partially Paid'))
        # cannot adjust more than the advance
        self.assertEqual(self.c.post('/api/accounting/advances/', {'kind': 'customer', 'id': 'R1', 'invoiceNumber': 'SINV-T-1', 'amount': 1}, format='json').status_code, 400)
        # 4. final payment Rs 8,80,000
        CustomerReceipt.objects.create(id='R2', receipt_number='RCT-2', receipt_date=TODAY, customer_id='C1', customer_name='Shree Ganesh Pharma',
                                       sales_invoice_number='SINV-T-1', amount=880000, amount_paid=880000)
        self.assertEqual(bal('Shree Ganesh Pharma'), D('0'))
        self.assertEqual(bal('Bank Account (Main)'), D('1180000'))
        self.assert_books_balance()

    def test_quotation_and_order_do_not_post(self):
        before = LedgerEntry.objects.count()
        from apps.crm.models import Quotation
        Quotation.objects.create(id='QT-X', quotation_number='QT-X', customer_name='X', revisions=[], status='approved')
        self.assertEqual(LedgerEntry.objects.count(), before)

    def test_auto_apply_advances_fifo(self):
        CustomerReceipt.objects.create(id='R1', receipt_number='RCT-1', receipt_date=TODAY, customer_id='C1', customer_name='Shree Ganesh Pharma', sales_invoice_number='', amount=100000)
        CustomerReceipt.objects.create(id='R2', receipt_number='RCT-2', receipt_date=TODAY, customer_id='C1', customer_name='Shree Ganesh Pharma', sales_invoice_number='', amount=50000)
        self.sales_invoice(taxable=100000)    # 1,18,000
        r = self.c.post('/api/accounting/advances/auto-apply/', {'kind': 'customer', 'invoiceNumber': 'SINV-T-1'}, format='json')
        self.assertEqual(r.json()['total'], 118000.0)
        self.assertEqual(SalesInvoice.objects.get(pk='SINV-T-1').outstanding_amount, D('0'))
        self.assertEqual(len(self.c.get('/api/accounting/advances/').json()), 1)      # 32,000 of the second advance is still open
        self.assert_books_balance()


class PurchaseTaxTests(AccountsFlowBase):
    def test_purchase_gst_tds_and_gst_settlement(self):
        self.purchase_invoice()
        self.assertEqual(bal('Jindal Stainless', True), D('472000'))
        self.assertEqual(bal('CGST Input') + bal('SGST Input'), D('72000'))
        # vendor payment with 2% TDS (194C, company PAN) on Rs 1,00,000
        calc = self.c.post('/api/accounting/tds-entries/calculate/', {'section': '194C', 'amount': 100000, 'party_pan': 'AAACJ1234F', 'party_id': 'S1', 'date': TODAY.isoformat()}, format='json').json()
        self.assertEqual((calc['rate'], calc['tds']), (2.0, 2000.0))
        SupplierPayment.objects.create(id='P1', payment_number='PAY-1', payment_date=TODAY, supplier_id='S1', supplier_name='Jindal Stainless',
                                       purchase_invoice_number='PINV-T-1', amount=98000, tds_section='194C', tds_rate=2, tds_amount=2000)
        self.assertEqual(bal('Jindal Stainless', True), D('372000'))        # 1,00,000 settled (98,000 cash + 2,000 TDS)
        self.assertEqual(bal('TDS Payable', True), D('2000'))
        self.assertEqual(TDSEntry.objects.get().tds_amount, D('2000'))
        # deposit the TDS
        e = TDSEntry.objects.get()
        r = self.c.post('/api/accounting/tds-entries/deposit/', {'ids': [e.pk], 'challan_no': 'CH-77', 'challan_date': TODAY.isoformat()}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(bal('TDS Payable', True), D('0'))
        self.assertTrue(TDSEntry.objects.get().deposited)
        # GST for the month: output 1,80,000 - input 72,000 = 1,08,000 (54,000 CGST + 54,000 SGST)
        self.sales_invoice()
        s = self.c.get('/api/accounting/finance-reports/gst-summary/?period=2026-12').json()
        self.assertEqual((s['outputGst']['cgst'], s['inputGst']['cgst'], s['netPayable'], s['cgstPayable'], s['sgstPayable']), (90000.0, 36000.0, 108000.0, 54000.0, 54000.0))
        self.assertEqual(s['ledgerPosition']['cashTotal'], 108000.0)
        r = self.c.post('/api/accounting/gst-payments/settle/', {'period': '2026-12', 'challan_no': 'GST-1'}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()['cashPaid'], '108000.00')
        for led in ('CGST Output', 'SGST Output', 'CGST Input', 'SGST Input'):
            self.assertEqual(bal(led), D('0'), led)
        self.assertEqual(self.c.post('/api/accounting/gst-payments/settle/', {'period': '2026-12'}, format='json').status_code, 400)   # not twice
        self.assert_books_balance()

    def test_igst_set_off_order(self):
        used, cash = FP.gst_setoff({'CGST': 0, 'SGST': 0, 'IGST': 100}, {'CGST': 30, 'SGST': 30, 'IGST': 0})
        self.assertEqual((used['CGST'], used['SGST'], cash['IGST']), (D('30'), D('30'), D('40')))    # CGST / SGST credit may pay IGST

    def test_vendor_advance_and_adjustment(self):
        SupplierPayment.objects.create(id='P0', payment_number='PAY-0', payment_date=TODAY, supplier_id='S1', supplier_name='Jindal Stainless', amount=100000)
        self.assertEqual(bal('Vendor Advance'), D('100000'))
        self.purchase_invoice(taxable=100000)    # 1,18,000
        r = self.c.post('/api/accounting/advances/', {'kind': 'vendor', 'id': 'P0', 'invoiceNumber': 'PINV-T-1', 'amount': 100000}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(bal('Vendor Advance'), D('0'))
        self.assertEqual(bal('Jindal Stainless', True), D('18000'))
        self.assert_books_balance()

    def test_three_way_match_flags_a_missing_grn(self):
        self.purchase_invoice()
        r = self.c.get('/api/accounting/finance-reports/three-way-match/?invoice=PINV-T-1').json()
        self.assertFalse(r['matched'])


class JobCostingTests(AccountsFlowBase):
    def test_job_costing_wip_to_fg_to_cogs(self):
        costs = [('material', 400000), ('labour', 120000), ('job_work', 60000), ('overhead', 50000), ('consumables', 40000), ('packing_transport', 30000)]
        for kind, amt in costs:
            r = self.c.post('/api/accounting/job-cost-entries/', {'entry_date': TODAY.isoformat(), 'job_number': 'JO-001', 'kind': kind, 'amount': amt}, format='json')
            self.assertEqual(r.status_code, 201, r.content)
        self.c.post('/api/accounting/job-cost-entries/', {'entry_date': TODAY.isoformat(), 'job_number': 'JO-001', 'kind': 'material', 'amount': 380000, 'is_estimate': True}, format='json')
        self.assertEqual(bal('Work in Progress'), D('700000'))                  # estimate is not posted
        r = self.c.post('/api/accounting/job-cost-entries/complete/', {'job_number': 'JO-001', 'date': TODAY.isoformat()}, format='json')
        self.assertEqual(r.json()['finishedGoodsValue'], 700000.0)
        self.assertEqual((bal('Work in Progress'), bal('Finished Goods')), (D('0'), D('700000')))
        self.sales_invoice(job='JO-001')                                         # goods sold -> COGS
        self.assertEqual((bal('Finished Goods'), bal('Cost of Goods Sold')), (D('0'), D('700000')))
        self.assertEqual(JobCostStatus.objects.get(job_number='JO-001').status, 'Sold')
        p = self.c.get('/api/accounting/job-cost-entries/job/JO-001/').json()
        self.assertEqual((p['sales'], p['actualCost'], p['profit'], p['marginPercent'], p['estimatedCost']), (1000000.0, 700000.0, 300000.0, 30.0, 380000.0))
        self.assertEqual(p['costVariance'], 320000.0)
        self.assert_books_balance()
        # cancelling the invoice puts the cost back into finished goods
        inv = SalesInvoice.objects.get(pk='SINV-T-1'); inv.status = 'Cancelled'; inv.save()
        self.assertEqual((bal('Finished Goods'), bal('Cost of Goods Sold')), (D('700000'), D('0')))

    def test_milestone_invoice_before_completion_does_not_book_cogs(self):
        self.c.post('/api/accounting/job-cost-entries/', {'entry_date': TODAY.isoformat(), 'job_number': 'JO-2', 'kind': 'material', 'amount': 1000}, format='json')
        self.sales_invoice(job='JO-2', taxable=5000)
        self.assertEqual(bal('Cost of Goods Sold'), D('0'))

    def test_invoice_raised_before_completion_books_cogs_at_completion(self):
        self.c.post('/api/accounting/job-cost-entries/', {'entry_date': TODAY.isoformat(), 'job_number': 'JO-4', 'kind': 'material', 'amount': 5000}, format='json')
        self.sales_invoice(job='JO-4', taxable=9000)
        self.assertEqual(bal('Cost of Goods Sold'), D('0'))
        self.c.post('/api/accounting/job-cost-entries/complete/', {'job_number': 'JO-4'}, format='json')
        self.assertEqual((bal('Cost of Goods Sold'), bal('Finished Goods'), bal('Work in Progress')), (D('5000'), D('0'), D('0')))
        self.assert_books_balance()

    def test_material_issue_becomes_wip(self):
        from apps.store.models import MaterialIssue
        MaterialIssue.objects.create(id='I1', issue_number='ISS-1', issue_date='2026-12-10', job_number='JO-3', total_issue_value=25000)
        self.assertEqual(bal('Work in Progress'), D('25000'))


class PartnerTests(AccountsFlowBase):
    def setUp(self):
        super().setUp()
        self.a = Partner.objects.create(name='Partner A', capital_ratio=60, profit_ratio=56)
        self.b = Partner.objects.create(name='Partner B', capital_ratio=40, profit_ratio=44)

    def txn(self, p, kind, amount, **kw):
        return self.c.post('/api/accounting/partner-transactions/', {'txn_date': TODAY.isoformat(), 'partner': p.pk, 'txn_type': kind, 'amount': amount, **kw}, format='json')

    def test_capital_remuneration_interest_loan_and_drawings(self):
        self.assertEqual(self.txn(self.a, 'capital', 3000000).status_code, 201)
        self.assertEqual(self.txn(self.b, 'capital', 2000000).status_code, 201)
        self.assertEqual(bal('Partner A - Capital A/c', True), D('3000000'))
        self.txn(self.a, 'remuneration', 1200000)
        self.txn(self.a, 'interest_on_capital', 600000)
        self.assertEqual(bal('Partner A - Current A/c', True), D('1800000'))
        self.assertEqual(bal('Partner Remuneration'), D('1200000'))
        self.txn(self.b, 'loan_received', 500000)
        self.assertEqual(bal('Partner B - Loan A/c', True), D('500000'))
        # personal drawing waits for approval and is NOT in the books until approved
        r = self.txn(self.a, 'drawing', 50000)
        self.assertEqual(r.json()['status'], 'Requested')
        self.assertEqual(bal('Partner A - Drawings'), D('0'))
        self.assertEqual(self.c.post(f"/api/accounting/partner-transactions/{r.json()['id']}/approve/", {}, format='json').status_code, 200)
        self.assertEqual(bal('Partner A - Drawings'), D('50000'))
        self.assert_books_balance()

    def test_profit_distribution_56_44(self):
        r = self.c.post('/api/accounting/profit-distributions/calculate/', {'distributable': 6329600}, format='json').json()
        self.assertEqual([l['amount'] for l in r['lines']], [3544576.0, 2785024.0])
        self.assertEqual(r['total'], 6329600.0)
        d = self.c.post('/api/accounting/profit-distributions/', {'financial_year': '2026-27', 'distribution_date': TODAY.isoformat(), 'distributable': 6329600,
                                                                  'net_profit': 6329600,
                                                                  'lines': [{'partnerId': self.a.pk, 'partner': 'Partner A', 'ratio': 56, 'amount': 3544576},
                                                                            {'partnerId': self.b.pk, 'partner': 'Partner B', 'ratio': 44, 'amount': 2785024}]}, format='json')   # as the screen sends them
        self.assertEqual(d.status_code, 201, d.content)
        self.assertEqual(bal('Partner A - Current A/c', True), D('0'))             # not posted until approved
        ok = self.c.post(f"/api/accounting/profit-distributions/{d.json()['id']}/approve/", {}, format='json')
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()['status'], 'Approved')
        self.assertEqual((bal('Partner A - Current A/c', True), bal('Partner B - Current A/c', True)), (D('3544576'), D('2785024')))
        self.assertEqual(bal('Profit & Loss Appropriation A/c'), D('6329600'))
        # profit credited to the account is different from paying it out
        self.txn(self.a, 'profit_withdrawal', 100000)
        self.assert_books_balance()

    def test_statement(self):
        self.txn(self.a, 'capital', 100000)
        s = self.c.get(f'/api/accounting/partners/{self.a.pk}/statement/').json()
        self.assertEqual(s['balances']['capital'], 100000.0)
        self.assertEqual(len(s['rows']), 1)


class ApprovalAndLockTests(AccountsFlowBase):
    def req(self, amount):
        from apps.accounting.ledger_models import PaymentRequest
        return PaymentRequest.objects.create(request_no=f'PR-T-{amount}', supplier_name='S', amount=amount, status='Pending')

    def test_tiers_without_linked_partners_fall_back_to_manager(self):
        self.assertEqual(FP.approval_requirements(5000)['level'], 1)
        self.assertEqual(FP.approval_requirements(50000)['level'], 2)
        self.assertEqual(FP.approval_requirements(500000)['needed'], 1)           # partners not linked to logins yet
        r = self.req(500000)
        self.assertEqual(self.c.post(f'/api/accounting/payment-requests/{r.pk}/approve/', {}, format='json').json()['status'], 'Approved')

    def test_both_partners_must_approve_large_payment(self):
        pa, pb = U.objects.create_user(id='PA', username='pa', password='x'), U.objects.create_user(id='PB', username='pb', password='x')
        Partner.objects.create(name='Partner A', user_id='PA'); Partner.objects.create(name='Partner B', user_id='PB')
        r = self.req(250000)
        self.assertEqual(self.c.post(f'/api/accounting/payment-requests/{r.pk}/approve/', {}, format='json').status_code, 403)   # admin is not a partner
        ca, cb = APIClient(), APIClient()
        ca.force_authenticate(pa); cb.force_authenticate(pb)
        one = ca.post(f'/api/accounting/payment-requests/{r.pk}/approve/', {}, format='json').json()
        self.assertEqual(one['status'], 'Pending')
        self.assertEqual(ca.post(f'/api/accounting/payment-requests/{r.pk}/approve/', {}, format='json').status_code, 403)       # same person twice
        self.assertEqual(self.c.post(f'/api/accounting/payment-requests/{r.pk}/pay/', {'amount': 1}, format='json').status_code, 400)   # not approved yet
        two = cb.post(f'/api/accounting/payment-requests/{r.pk}/approve/', {}, format='json').json()
        self.assertEqual(two['status'], 'Approved')

    def test_pay_with_tds(self):
        r = self.req(9000)
        self.c.post(f'/api/accounting/payment-requests/{r.pk}/approve/', {}, format='json')
        p = self.c.post(f'/api/accounting/payment-requests/{r.pk}/pay/', {'amount': 9000, 'tds_section': '194C', 'tds_rate': 2, 'tds_amount': 180}, format='json')
        self.assertEqual(p.status_code, 200, p.content)
        self.assertEqual(bal('TDS Payable', True), D('180'))

    def test_books_lock_date(self):
        self.assertEqual(self.c.post('/api/accounting/policy/', {'lock_date': '2026-11-30'}, format='json').json()['lockDate'], '2026-11-30')
        body = {'id': 'JV-LOCK', 'journal_number': 'JV-LOCK', 'journal_date': '2026-11-15', 'narration': 'late', 'lines': [], 'status': 'Posted'}
        r = self.c.post('/api/accounting/journal-entries/', body, format='json')
        self.assertEqual((r.status_code, r.json().get('code')), (400, 'BOOKS_LOCKED'))
        body.update(id='JV-OK', journal_number='JV-OK', journal_date='2026-12-02')
        self.assertEqual(self.c.post('/api/accounting/journal-entries/', body, format='json').status_code, 201)
        self.c.post('/api/accounting/policy/', {'lock_date': ''}, format='json')
        body.update(id='JV-LOCK', journal_number='JV-LOCK', journal_date='2026-11-15')
        self.assertEqual(self.c.post('/api/accounting/journal-entries/', body, format='json').status_code, 201)

    def test_closing_checklist(self):
        r = self.c.get('/api/accounting/closing/?type=monthly&period=2026-11').json()
        self.assertEqual((r['total'], r['completed']), (7, 0))
        self.assertEqual(self.c.post('/api/accounting/closing/', {'action': 'close', 'type': 'monthly', 'period': '2026-11'}, format='json').status_code, 400)
        for it in r['items']:
            self.c.post('/api/accounting/closing/', {'action': 'toggle', 'type': 'monthly', 'period': '2026-11', 'key': it['key'], 'done': True}, format='json')
        ok = self.c.post('/api/accounting/closing/', {'action': 'close', 'type': 'monthly', 'period': '2026-11'}, format='json')
        self.assertEqual(ok.json()['lockDate'], '2026-11-30')
        yr = self.c.get('/api/accounting/closing/?type=yearly&period=2026-27').json()
        self.assertEqual(yr['total'], 8)


class LoanAndReportTests(AccountsFlowBase):
    def test_loan_schedule_and_emi_posting(self):
        r = self.c.post('/api/accounting/finance-loans/', {'lender': 'SBI', 'loan_type': 'Term Loan', 'sanctioned_amount': 100000, 'interest_rate': 12,
                                                          'tenure_months': 12, 'start_date': '2026-12-01'}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        loan = self.c.get(f"/api/accounting/finance-loans/{r.json()['id']}/").json()
        self.assertEqual(len(loan['emis']), 12)
        self.assertAlmostEqual(sum(e['principal'] for e in loan['emis']), 100000.0, places=2)
        self.assertAlmostEqual(float(loan['emiAmount']), 8884.88, places=1)
        self.c.post(f"/api/accounting/finance-loans/{loan['id']}/disburse/", {}, format='json')
        self.assertEqual(bal('SBI - Term Loan', True), D('100000'))
        p = self.c.post(f"/api/accounting/finance-loans/{loan['id']}/pay-emi/", {}, format='json')
        self.assertEqual(p.status_code, 200, p.content)
        self.assertEqual(bal('Interest on Loan'), D('1000.00'))                    # 1% of 1,00,000 for the first month
        self.assert_books_balance()

    def test_aging_and_msme(self):
        self.sales_invoice(day=date(2026, 6, 1))
        r = self.c.get('/api/accounting/finance-reports/aging/?type=customer&as_on=2026-12-10').json()
        self.assertEqual(r['rows'][0]['bucket'], '90+')
        self.assertEqual(r['total'], 1180000.0)

    def test_budget_vs_actual_and_forecast(self):
        self.c.post('/api/accounting/budget-lines/', {'financial_year': '2026-27', 'month': 0, 'head': 'SALES GST @ 18%', 'budget_amount': 2000000}, format='json')
        self.sales_invoice()
        r = self.c.get('/api/accounting/finance-reports/budget-vs-actual/?fy=2026-27').json()
        self.assertEqual((r['rows'][0]['budget'], r['rows'][0]['actual'], r['rows'][0]['usedPercent']), (2000000.0, 1000000.0, 50.0))
        f = self.c.get('/api/accounting/finance-reports/cashflow-forecast/?months=3').json()
        self.assertEqual(len(f['rows']), 3)

    def test_rebuild_reproduces_the_same_books(self):
        self.sales_invoice(job='J9')
        self.c.post('/api/accounting/job-cost-entries/', {'entry_date': TODAY.isoformat(), 'job_number': 'J9', 'kind': 'material', 'amount': 1000}, format='json')
        self.c.post('/api/accounting/job-cost-entries/complete/', {'job_number': 'J9'}, format='json')
        before = sorted((e.voucher_no, str(e.ledger_id), e.debit, e.credit) for e in LedgerEntry.objects.all())
        posting.rebuild_all()
        self.assertEqual(sorted((e.voucher_no, str(e.ledger_id), e.debit, e.credit) for e in LedgerEntry.objects.all()), before)

    def test_dashboard_in_one_call(self):
        self.sales_invoice()
        d = self.c.get('/api/accounting/finance-reports/dashboard/').json()
        self.assertEqual(d['receivable'], 1180000.0)
        self.assertIn('gstPayable', d)


class PurchaseBillTaxablePostingTests(APITestCase):
    """The bill screen sends subTotal: the purchase used to land in Suspense instead of the Purchase ledger."""

    def test_subtotal_posts_to_purchase_not_suspense(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIClient
        from apps.accounting.ledger_models import LedgerEntry
        c = APIClient()
        c.force_authenticate(get_user_model().objects.create_superuser(username='pb_qa', password='x', email='p@x.y'))
        r = c.post('/api/purchase-invoices/', {
            'invoiceNumber': 'PBILL-T-1', 'vendorInvoiceNumber': 'V-1', 'invoiceDate': '2026-12-03', 'dueDate': '2027-01-02',
            'supplierId': 'S-1', 'supplierName': 'Mumbai Metals', 'supplierGstin': '27AAACM5678K1ZZ',
            'items': [{'description': 'SS sheet', 'hsnSac': '7219', 'quantity': 1, 'unitPrice': 50000}],
            'subTotal': 50000, 'cgstAmount': 0, 'sgstAmount': 0, 'igstAmount': 9000, 'grandTotal': 59000, 'status': 'Posted'}, format='json')
        self.assertIn(r.status_code, (200, 201), r.content)
        rows = {e.ledger.name: (e.debit, e.credit) for e in LedgerEntry.objects.filter(source_type='PurchaseInvoice')}
        self.assertNotIn('Suspance A/c', rows)
        self.assertEqual(rows['Purchase - GST (OGS)'][0], 50000)
        self.assertEqual(rows['IGST Input'][0], 9000)
