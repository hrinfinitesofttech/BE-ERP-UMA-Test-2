"""Ledger posting + business rules for the finance layer (partners, job costing, GST, TDS, advances, loans)."""
import logging
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Sum

from . import posting
from .posting import dec, get_ledger, post_lines, unpost, bank_cash_ledger, party_ledger
from .ledger_models import Ledger, LedgerEntry, Voucher
from .finance_models import (AccountingPolicy, ClosingTask, FinanceLoan, GSTPayment, JobCostEntry, JobCostStatus, LoanEMI, Partner,
                             PartnerTransaction, ProfitDistribution, TDSEntry, TDSSection)

log = logging.getLogger(__name__)
ZERO = Decimal('0')


def next_no(model, field, prefix):
    year = date.today().year
    n = model.all_objects.count() + 1 if hasattr(model, 'all_objects') else model.objects.count() + 1
    while True:
        no = f'{prefix}-{year}-{n:04d}'
        mgr = model.all_objects if hasattr(model, 'all_objects') else model.objects
        if not mgr.filter(**{field: no}).exists():
            return no
        n += 1


def fy_code(d):
    y = d.year if d.month >= 4 else d.year - 1
    return f'{y}-{str(y + 1)[2:]}'


def fy_start(code):
    return date(int(code[:4]), 4, 1)


def quarter_of(d):
    return {4: 'Q1', 5: 'Q1', 6: 'Q1', 7: 'Q2', 8: 'Q2', 9: 'Q2', 10: 'Q3', 11: 'Q3', 12: 'Q3', 1: 'Q4', 2: 'Q4', 3: 'Q4'}[d.month]


# ======================================================================================= vouchers made by the engine
def make_voucher(vtype, vdate, narration, lines, ref='', created_by='System', prefix='JV'):
    """Create a Posted Voucher (it posts itself through the Voucher signal). lines: [(ledger_name, group, debit, credit)]"""
    total = sum(dec(l[2]) for l in lines)
    v = Voucher.objects.create(
        voucher_no=next_no(Voucher, 'voucher_no', prefix), voucher_type=vtype, voucher_date=vdate, reference=ref, narration=narration,
        lines=[{'ledger_name': l[0], 'debit': float(dec(l[2])), 'credit': float(dec(l[3]))} for l in lines],
        total_amount=total, status='Posted', created_by=created_by)
    for name, group, *_ in lines:   # make sure each ledger exists in its intended group
        get_ledger(name, group)
    return v


# ======================================================================================= partners
def partner_ledgers(p):
    return {
        'capital': get_ledger(f'{p.name} - Capital A/c', 'Capital Account'),
        'current': get_ledger(f'{p.name} - Current A/c', 'Capital Account'),
        'drawings': get_ledger(f'{p.name} - Drawings', 'Capital Account'),
        'loan': get_ledger(f'{p.name} - Loan A/c', 'Loans (Liability)'),
    }


def post_partner_txn(t):
    if (t.status or '').lower() != 'approved':
        return unpost('PartnerTransaction', t.pk)
    p, L = t.partner, partner_ledgers(t.partner)
    amt, tds = dec(t.amount), dec(t.tds_amount)
    bank = bank_cash_ledger(t.payment_mode, t.bank_name)
    tds_led = get_ledger('TDS Payable', 'Duties & Taxes')
    k = t.txn_type
    if k in ('capital', 'additional_capital'):
        lines = [(bank, amt, 0), (L['capital'], 0, amt)]
    elif k == 'drawing':
        lines = [(L['drawings'], amt, 0), (bank, 0, amt)]
    elif k == 'remuneration':
        lines = [(get_ledger('Partner Remuneration', 'Indirect Expenses'), amt, 0), (L['current'], 0, amt - tds)]
        if tds > 0:
            lines.append((tds_led, 0, tds))
    elif k == 'interest_on_capital':
        lines = [(get_ledger('Interest on Partner Capital', 'Indirect Expenses'), amt, 0), (L['current'], 0, amt - tds)]
        if tds > 0:
            lines.append((tds_led, 0, tds))
    elif k == 'interest_on_drawings':
        lines = [(L['current'], amt, 0), (get_ledger('Interest on Partner Drawings', 'Indirect Incomes'), 0, amt)]
    elif k == 'loan_received':
        lines = [(bank, amt, 0), (L['loan'], 0, amt)]
    elif k == 'loan_repaid':
        lines = [(L['loan'], amt, 0), (bank, 0, amt)]
    elif k == 'expense_paid':
        lines = [(get_ledger(t.ledger_name or 'Mics. Exp.', 'Indirect Expenses'), amt, 0), (L['current'], 0, amt)]
    elif k == 'profit_withdrawal':
        lines = [(L['current'], amt, 0), (bank, 0, amt)]
    elif k == 'settlement':
        lines = [(L['capital'], amt, 0), (bank, 0, amt)]
    else:
        return
    post_lines('PartnerTransaction', t.pk, 'Partner', t.txn_no, t.txn_date, lines, t.narration or f'{k.replace("_", " ").title()} - {p.name}')


def post_profit_distribution(d):
    if d.status != 'Approved':
        return unpost('ProfitDistribution', d.pk)
    appr = get_ledger('Profit & Loss Appropriation A/c', 'Profit & Loss A/c')
    lines = []
    from apps.core.keys import both_cases
    for ln in d.lines or []:
        ln = both_cases(ln)      # the screen's lines are stored with snake_case keys (partner_id)
        p = Partner.objects.filter(pk=ln.get('partnerId')).first()
        if not p:
            continue
        amt = dec(ln.get('amount'))
        lines += [(appr, amt, 0, f'Profit share {p.name}'), (partner_ledgers(p)['current'], 0, amt, f'Profit share {p.name}')]
    post_lines('ProfitDistribution', d.pk, 'Partner', d.dist_no, d.distribution_date, lines, f'Profit distribution FY {d.financial_year}')


def calculate_distribution(distributable, partners=None, use_capital_ratio=False):
    """Share = distributable x profit ratio. The last partner takes the rounding difference, so shares add up exactly."""
    partners = list(partners or Partner.objects.filter(status='Active'))
    total_ratio = sum((p.capital_ratio if use_capital_ratio else p.profit_ratio) for p in partners) or Decimal('100')
    out, given = [], ZERO
    for i, p in enumerate(partners):
        ratio = p.capital_ratio if use_capital_ratio else p.profit_ratio
        amt = (dec(distributable) * ratio / total_ratio).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if i == len(partners) - 1:
            amt = dec(distributable) - given
        given += amt
        out.append({'partnerId': p.pk, 'partner': p.name, 'ratio': float(ratio), 'amount': float(amt)})
    return out


def ledger_closing(ledger, upto=None, credit_normal=False):
    qs = LedgerEntry.objects.filter(ledger=ledger)
    if upto:
        qs = qs.filter(voucher_date__lte=upto)
    a = qs.aggregate(d=Sum('debit'), c=Sum('credit'))
    signed = ledger.signed_opening + (a['d'] or ZERO) - (a['c'] or ZERO)
    return -signed if credit_normal else signed


def partner_statement(p, d_from=None, d_to=None):
    """Complete individual ledger of a partner: capital, current account, drawings and loan (credit balances are positive)."""
    rows, balances = [], {}
    for key, led in partner_ledgers(p).items():
        qs = LedgerEntry.objects.filter(ledger=led)
        opening = led.signed_opening
        if d_from:
            a = qs.filter(voucher_date__lt=d_from).aggregate(d=Sum('debit'), c=Sum('credit'))
            opening += (a['d'] or ZERO) - (a['c'] or ZERO)
            qs = qs.filter(voucher_date__gte=d_from)
        if d_to:
            qs = qs.filter(voucher_date__lte=d_to)
        run = opening
        for e in qs.order_by('voucher_date', 'id'):
            run += e.debit - e.credit
            rows.append({'ledger': key, 'date': e.voucher_date.isoformat(), 'voucherNo': e.voucher_no, 'voucherType': e.voucher_type,
                         'narration': e.narration, 'debit': float(e.debit), 'credit': float(e.credit), 'balance': float(-run)})
        balances[key] = float(-run)
    rows.sort(key=lambda r: (r['date'], r['voucherNo']))
    return {'partner': {'id': p.pk, 'name': p.name, 'pan': p.pan, 'capitalRatio': float(p.capital_ratio), 'profitRatio': float(p.profit_ratio)},
            'balances': balances, 'rows': rows,
            'equity': balances['capital'] + balances['current'] + balances['drawings']}


# ======================================================================================= approval tiers
def approval_requirements(amount):
    """Maker-checker: <= manager limit: Accounts Manager; <= single-partner limit: any one Partner; above: both Partners."""
    pol = AccountingPolicy.load()
    amount = dec(amount)
    linked = Partner.objects.filter(status='Active').exclude(user_id='')
    two_partners = linked.count() >= 2
    if amount <= pol.manager_limit:
        return {'level': 1, 'label': 'Accounts Manager', 'needed': 1, 'roles': ['manager']}
    if amount <= pol.single_partner_limit:
        return {'level': 2, 'label': 'Any one Partner', 'needed': 1, 'roles': ['partner'] if linked.exists() else ['manager']}
    return {'level': 3, 'label': 'Both Partners', 'needed': 2 if two_partners else 1, 'roles': ['partner'] if two_partners else ['manager']}


def approver_role(user):
    from apps.core.rbac_permissions import is_department_manager
    if Partner.objects.filter(user_id=str(getattr(user, 'id', '')), status='Active').exists():
        return 'partner'
    if is_department_manager(user) or getattr(user, 'is_superuser', False):
        return 'manager'
    return ''


def add_approval(approvals, user, requirement):
    """Returns (new_list, error). One approval per person; the role must satisfy the requirement."""
    role = approver_role(user)
    uid = str(getattr(user, 'id', '') or getattr(user, 'username', ''))
    if not role:
        return approvals, 'You are not allowed to approve payments.'
    if requirement['roles'] == ['partner'] and role != 'partner':
        return approvals, f'This amount needs {requirement["label"]} approval.'
    if any(a.get('userId') == uid for a in approvals):
        return approvals, 'You have already approved this.'
    from django.utils import timezone
    return approvals + [{'userId': uid, 'by': getattr(user, 'name', '') or getattr(user, 'username', ''), 'role': role,
                         'at': timezone.now().isoformat()}], None


def is_fully_approved(approvals, requirement):
    return len(approvals or []) >= requirement['needed']


# ======================================================================================= job costing
COST_CONTRA = {'material': 'Material Transferred to WIP', 'labour': 'Labour Allocated to WIP', 'job_work': 'Job Work Transferred to WIP',
               'overhead': 'Overhead Absorbed in WIP', 'consumables': 'Consumables Transferred to WIP',
               'packing_transport': 'Packing & Transport Allocated to WIP', 'rework': 'Rework Cost Transferred to WIP', 'other': 'Other Cost Transferred to WIP'}


def job_totals(job):
    qs = JobCostEntry.objects.filter(job_number=job)
    act = {k: ZERO for k in COST_CONTRA}
    est = {k: ZERO for k in COST_CONTRA}
    for e in qs:
        (est if e.is_estimate else act)[e.kind] += e.amount
    return act, est


def refresh_job_status(job):
    act, _ = job_totals(job)
    st, _ = JobCostStatus.objects.get_or_create(job_number=job)
    st.wip_value = sum(act.values())
    st.save()
    return st


def post_job_cost(e):
    if e.is_estimate:
        unpost('JobCostEntry', e.pk)
        return
    amt = dec(e.amount)
    post_lines('JobCostEntry', e.pk, 'Journal', e.entry_no, e.entry_date,
               [(get_ledger('Work in Progress', 'Manufacturing WIP & FG'), amt, 0, f'{e.job_number} {e.kind}'),
                (get_ledger(COST_CONTRA.get(e.kind, COST_CONTRA['other']), 'Direct Expenses'), 0, amt, f'{e.job_number} {e.kind}')],
               e.description or f'{e.kind.replace("_", " ").title()} cost - {e.job_number}')
    refresh_job_status(e.job_number)


def complete_job(job, on=None):
    """Production complete: WIP -> Finished Goods for the whole actual job cost."""
    st = refresh_job_status(job)
    total = dec(st.wip_value)
    if st.status == 'Sold':
        return st
    post_lines('JobComplete', job, 'Journal', f'FG-{job}', on or date.today(),
               [(get_ledger('Finished Goods', 'Manufacturing WIP & FG'), total, 0), (get_ledger('Work in Progress', 'Manufacturing WIP & FG'), 0, total)],
               f'Production complete - {job} moved from WIP to Finished Goods')
    st.status, st.fg_value, st.completed_on = 'Completed', total, on or date.today()
    st.save()
    # goods that were already invoiced (advance / milestone invoice raised before completion): the cost of sales is booked now
    from .models import SalesInvoice
    inv = next((i for i in SalesInvoice.objects.filter(job_number=job).order_by('invoice_date', 'id') if (i.status or '').lower() not in posting.SKIP_STATUSES), None)
    if inv:
        post_cogs_for_invoice(inv)
    return st


def reopen_job(job):
    st = JobCostStatus.objects.filter(job_number=job).first()
    if st and st.status == 'Completed':
        unpost('JobComplete', job)
        st.status, st.fg_value, st.completed_on = 'WIP', ZERO, None
        st.save()
    return st


def post_cogs_for_invoice(inv):
    job = (inv.job_number or '').strip()
    if not job:
        return
    st = JobCostStatus.objects.filter(job_number=job).first()
    if not st or st.status != 'Completed':
        return    # still in progress (milestone / advance invoice) or already recognised by an earlier invoice
    total = dec(st.fg_value)
    post_lines('JobCOGS', inv.pk, 'Journal', f'COGS-{inv.invoice_number}', inv.invoice_date,
               [(get_ledger('Cost of Goods Sold', 'Direct Expenses'), total, 0), (get_ledger('Finished Goods', 'Manufacturing WIP & FG'), 0, total)],
               f'Cost of goods sold - {job} (Invoice {inv.invoice_number})')
    st.status, st.cogs_value, st.sold_invoice = 'Sold', total, inv.invoice_number
    st.save()


def unpost_cogs_for_invoice(inv):
    st = JobCostStatus.objects.filter(job_number=(inv.job_number or '').strip(), sold_invoice=inv.invoice_number).first()
    if st:
        unpost('JobCOGS', inv.pk)
        st.status, st.cogs_value, st.sold_invoice = 'Completed', ZERO, ''
        st.save()


def job_profitability(job):
    """Sales (excluding GST) against actual cost: profit, margin, estimate vs actual per head."""
    from .models import SalesInvoice
    act, est = job_totals(job)
    invs = [i for i in SalesInvoice.objects.filter(job_number=job) if (i.status or '').lower() not in posting.SKIP_STATUSES]
    sales = sum((dec(i.taxable_amount or i.subtotal) for i in invs), ZERO)
    cost = sum(act.values())
    est_cost = sum(est.values())
    profit = sales - cost
    heads = [{'kind': k, 'label': dict(JobCostEntry._meta.get_field('kind').choices)[k], 'estimated': float(est[k]), 'actual': float(act[k]),
              'variance': float(act[k] - est[k])} for k in COST_CONTRA if act[k] or est[k]]
    st = JobCostStatus.objects.filter(job_number=job).first()
    return {'job': job, 'sales': float(sales), 'actualCost': float(cost), 'estimatedCost': float(est_cost), 'costVariance': float(cost - est_cost),
            'profit': float(profit), 'marginPercent': float((profit / sales * 100).quantize(Decimal('0.01'))) if sales else 0.0,
            'status': st.status if st else 'WIP', 'invoices': [i.invoice_number for i in invs], 'heads': heads}


# ======================================================================================= GST
HEADS = ('CGST', 'SGST', 'IGST')


def gst_ledger_balances(upto):
    out, inp = {}, {}
    for h in HEADS:
        for kind, store in (('Output', out), ('Input', inp)):
            led = Ledger.objects.filter(name__iexact=f'{h} {kind}').first()
            bal = ledger_closing(led, upto, credit_normal=(kind == 'Output')) if led else ZERO
            store[h] = bal if kind == 'Output' else bal     # Output credit-positive, Input debit-positive
    return out, inp


def gst_setoff(out, inp):
    """GST utilisation order: IGST credit -> IGST, CGST, SGST;  CGST credit -> CGST, IGST;  SGST credit -> SGST, IGST."""
    o = {h: max(dec(out[h]), ZERO) for h in HEADS}
    i = {h: max(dec(inp[h]), ZERO) for h in HEADS}
    used = {h: ZERO for h in HEADS}

    def use(frm, to):
        n = min(i[frm], o[to])
        i[frm] -= n; o[to] -= n; used[frm] += n
    use('IGST', 'IGST'); use('IGST', 'CGST'); use('IGST', 'SGST')
    use('CGST', 'CGST'); use('CGST', 'IGST')
    use('SGST', 'SGST'); use('SGST', 'IGST')
    return used, o      # credit used per head, cash still payable per output head


def post_gst_payment(p):
    lines = [(get_ledger('CGST Output', 'Duties & Taxes'), p.output_cgst, 0), (get_ledger('SGST Output', 'Duties & Taxes'), p.output_sgst, 0),
             (get_ledger('IGST Output', 'Duties & Taxes'), p.output_igst, 0),
             (get_ledger('CGST Input', 'Duties & Taxes'), 0, p.itc_cgst), (get_ledger('SGST Input', 'Duties & Taxes'), 0, p.itc_sgst),
             (get_ledger('IGST Input', 'Duties & Taxes'), 0, p.itc_igst), (bank_cash_ledger('bank', p.bank_name), 0, p.cash_paid)]
    post_lines('GSTPayment', p.pk, 'Payment', p.payment_no, p.payment_date, lines, f'GST paid for {p.period} (challan {p.challan_no})')


def settle_gst(period, bank_name='', challan_no='', pay_date=None, user=''):
    y, m = int(period[:4]), int(period[5:7])
    end = (date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1))
    out, inp = gst_ledger_balances(end)
    used, cash = gst_setoff(out, inp)
    # entries of earlier settlements are already in the balances, so only what is still open is paid now
    total_out = sum(max(dec(out[h]), ZERO) for h in HEADS)
    if total_out <= 0:
        raise ValueError('There is no output GST payable for this period.')
    p = GSTPayment.objects.create(
        payment_no=next_no(GSTPayment, 'payment_no', 'GSTP'), period=period, payment_date=pay_date or end,
        output_cgst=max(dec(out['CGST']), ZERO), output_sgst=max(dec(out['SGST']), ZERO), output_igst=max(dec(out['IGST']), ZERO),
        itc_cgst=used['CGST'], itc_sgst=used['SGST'], itc_igst=used['IGST'], cash_paid=sum(cash.values(), ZERO),
        bank_name=bank_name, challan_no=challan_no, created_by=user)
    return p


# ======================================================================================= TDS
def tds_section_for(section, on):
    return (TDSSection.objects.filter(section=section, effective_from__lte=on, is_active=True)
            .exclude(effective_to__lt=on).order_by('-effective_from').first())


def calc_tds(section, amount, party_pan='', party_type='Supplier', party_id='', on=None, party_is_company=None, exclude_source=None):
    """TDS on `amount` as per the rate master: threshold (single bill / yearly aggregate), PAN missing -> higher rate."""
    on = on or date.today()
    sec = tds_section_for(section, on)
    if not sec:
        return {'section': section, 'rate': 0, 'tds': 0, 'applicable': False, 'reason': f'Section {section} is not in the TDS master for {on}.'}
    amount = dec(amount)
    fy = fy_code(on)
    prior = TDSEntry.objects.filter(section=section, financial_year=fy, party_id=party_id) if party_id else TDSEntry.objects.none()
    if exclude_source:
        prior = prior.exclude(source_type=exclude_source[0], source_ref=exclude_source[1])
    ytd = prior.aggregate(a=Sum('base_amount'))['a'] or ZERO
    if party_is_company is None:
        pan = (party_pan or '').upper()
        party_is_company = len(pan) >= 4 and pan[3] in 'CFT'
    rate = sec.rate_company if party_is_company else sec.rate_individual
    reason = ''
    if not (party_pan or '').strip():
        rate = max(rate, sec.rate_no_pan)
        reason = 'PAN not available: higher rate applied.'
    applicable = True
    if sec.single_threshold and amount < sec.single_threshold and (ytd + amount) < (sec.annual_threshold or sec.single_threshold):
        applicable, reason = False, 'Below the single-payment and yearly threshold.'
    if sec.annual_threshold and (ytd + amount) <= sec.annual_threshold and not sec.single_threshold:
        applicable, reason = False, 'Yearly threshold not crossed yet.'
    tds = (amount * rate / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if applicable else ZERO
    return {'section': section, 'rate': float(rate), 'tds': float(tds), 'applicable': applicable, 'reason': reason, 'ytd': float(ytd),
            'threshold': float(sec.single_threshold), 'annualThreshold': float(sec.annual_threshold)}


def sync_tds_entry(source_type, source_ref, on, section, rate, amount_tds, base, party_type, party_id, party_name, party_pan):
    existing = TDSEntry.all_objects.filter(source_type=source_type, source_ref=source_ref).first()
    tds_dec = dec(amount_tds)
    base_dec = dec(base)
    if tds_dec <= 0 or not section:
        if existing and not existing.deposited:
            existing.delete()
        return None
    rate_dec = dec(rate)
    # Keep TDS register rate consistent if user manually overrode TDS amount (e.g. 2,000 on 1,18,000 instead of 20% = 23,600)
    if base_dec > 0:
        expected = (base_dec * rate_dec / Decimal('100')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if rate_dec <= 0 or abs(expected - tds_dec) > max(Decimal('2'), tds_dec * Decimal('0.25')):
            rate_dec = (tds_dec * Decimal('100') / base_dec).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    fields = dict(entry_date=on, section=section, party_type=party_type, party_id=str(party_id or ''), party_name=party_name, party_pan=party_pan or '',
                  base_amount=base_dec, rate=rate_dec, tds_amount=tds_dec, financial_year=fy_code(on), quarter=quarter_of(on))
    if existing:
        for k, v in fields.items():
            setattr(existing, k, v)
        existing.is_active, existing.deleted_at = True, None
        existing.save()
        return existing
    return TDSEntry.objects.create(entry_no=next_no(TDSEntry, 'entry_no', 'TDS'), source_type=source_type, source_ref=source_ref, **fields)


def deposit_tds(entries, challan_no, challan_date, bank_name='', user=''):
    entries = [e for e in entries if not e.deposited]
    if not entries:
        raise ValueError('Nothing to deposit.')
    total = sum((e.tds_amount for e in entries), ZERO)
    v = make_voucher('Payment', challan_date, f'TDS deposited, challan {challan_no}',
                     [('TDS Payable', 'Duties & Taxes', total, 0), (bank_cash_ledger('bank', bank_name).name, 'Bank Accounts', 0, total)],
                     ref=challan_no, created_by=user, prefix='TDSD')
    for e in entries:
        e.deposited, e.challan_no, e.challan_date, e.deposit_voucher_no = True, challan_no, challan_date, v.voucher_no
        e.save()
    return v, total


# ======================================================================================= advances
def customer_advance_balance(receipt):
    used = sum(dec(a.get('amount')) for a in (receipt.allocations or []))
    return dec(receipt.amount or receipt.amount_paid) + dec(receipt.tds_deducted_by_customer) - used if posting.is_advance_receipt(receipt) else ZERO


def _apply_to_invoice(inv, amt):
    inv.paid_amount = dec(inv.paid_amount) + amt
    inv.outstanding_amount = max(ZERO, dec(inv.grand_total) - dec(inv.paid_amount))
    inv.payment_status = 'Paid' if inv.outstanding_amount <= 0 else 'Partially Paid'
    if inv.outstanding_amount <= 0 and hasattr(inv, 'status'):
        inv.status = 'Paid'
    inv.save()


@transaction.atomic
def adjust_customer_advance(receipt, invoice, amount, user=''):
    amt = dec(amount)
    if amt <= 0:
        raise ValueError('Enter an amount greater than 0.')
    if amt > customer_advance_balance(receipt):
        raise ValueError('The amount is more than the unadjusted advance of this receipt.')
    if amt > dec(invoice.outstanding_amount if invoice.outstanding_amount else dec(invoice.grand_total) - dec(invoice.paid_amount)):
        raise ValueError('The amount is more than the invoice outstanding.')
    v = make_voucher('Journal', date.today(), f'Advance {receipt.receipt_number} adjusted against {invoice.invoice_number}',
                     [('Customer Advance', 'Current Liabilities', amt, 0), (party_ledger('customer', invoice.customer_id, invoice.customer_name).name, 'Sundry Debtors', 0, amt)],
                     ref=receipt.receipt_number, created_by=user, prefix='ADJC')
    receipt.allocations = list(receipt.allocations or []) + [{'invoiceNumber': invoice.invoice_number, 'amount': float(amt), 'voucherNo': v.voucher_no}]
    receipt.save()
    _apply_to_invoice(invoice, amt)
    return v


def vendor_advance_balance(payment):
    if not posting.is_advance_payment(payment):
        return ZERO
    used = sum(dec(a.get('amount')) for a in (payment.allocations or []))
    return dec(payment.amount) + dec(payment.tds_amount) - used


@transaction.atomic
def adjust_vendor_advance(payment, invoice, amount, user=''):
    amt = dec(amount)
    if amt <= 0:
        raise ValueError('Enter an amount greater than 0.')
    if amt > vendor_advance_balance(payment):
        raise ValueError('The amount is more than the unadjusted advance of this payment.')
    if amt > dec(invoice.outstanding_amount if invoice.outstanding_amount else dec(invoice.grand_total) - dec(invoice.paid_amount)):
        raise ValueError('The amount is more than the bill outstanding.')
    v = make_voucher('Journal', date.today(), f'Advance {payment.payment_number} adjusted against bill {invoice.invoice_number}',
                     [(party_ledger('supplier', invoice.supplier_id, invoice.supplier_name).name, 'Sundry Creditors', amt, 0), ('Vendor Advance', 'Loans & Advances (Asset)', 0, amt)],
                     ref=payment.payment_number, created_by=user, prefix='ADJV')
    payment.allocations = list(payment.allocations or []) + [{'invoiceNumber': invoice.invoice_number, 'amount': float(amt), 'voucherNo': v.voucher_no}]
    payment.save()
    _apply_to_invoice(invoice, amt)
    return v


# ======================================================================================= loans
def build_schedule(loan):
    """Reducing-balance EMI schedule (the EMI is computed when it was not given)."""
    loan.emis.all().delete()
    n, P, r = loan.tenure_months, dec(loan.sanctioned_amount), dec(loan.interest_rate) / 1200
    if n <= 0 or P <= 0:
        return []
    emi = dec(loan.emi_amount)
    if emi <= 0:
        emi = (P / n) if r == 0 else (P * r * (1 + r) ** n / ((1 + r) ** n - 1))
        emi = dec(emi)
        loan.emi_amount = emi
        loan.save(update_fields=['emi_amount'])
    bal, rows = P, []
    for k in range(1, n + 1):
        interest = dec(bal * r)
        principal = dec(min(bal, emi - interest)) if k < n else dec(bal)
        due = loan.start_date.replace(day=1)
        month = due.month - 1 + k
        due = date(due.year + month // 12, month % 12 + 1, min(loan.start_date.day, 28))
        rows.append(LoanEMI(loan=loan, seq=k, due_date=due, principal=principal, interest=interest))
        bal -= principal
    LoanEMI.objects.bulk_create(rows)
    return rows


def loan_ledger(loan):
    return get_ledger(f'{loan.lender} - {loan.loan_type}', 'Loans (Liability)')


def disburse_loan(loan, bank_name='', user=''):
    return make_voucher('Receipt', loan.start_date, f'{loan.loan_type} received from {loan.lender}',
                        [(bank_cash_ledger('bank', bank_name).name, 'Bank Accounts', loan.sanctioned_amount, 0), (loan_ledger(loan).name, 'Loans (Liability)', 0, loan.sanctioned_amount)],
                        ref=loan.loan_no, created_by=user, prefix='LND')


def pay_emi(emi, paid_date=None, bank_name='', user=''):
    if emi.paid:
        raise ValueError('This EMI is already paid.')
    loan = emi.loan
    total = emi.principal + emi.interest
    v = make_voucher('Payment', paid_date or date.today(), f'EMI {emi.seq} of {loan.loan_no} ({loan.lender})',
                     [(loan_ledger(loan).name, 'Loans (Liability)', emi.principal, 0), (get_ledger('Interest on Loan', 'Indirect Expenses').name, 'Indirect Expenses', emi.interest, 0),
                      (bank_cash_ledger('bank', bank_name).name, 'Bank Accounts', 0, total)],
                     ref=loan.loan_no, created_by=user, prefix='EMI')
    emi.paid, emi.paid_date, emi.voucher_no = True, paid_date or date.today(), v.voucher_no
    emi.save()
    return v


# ======================================================================================= rebuild support
EXTRA_POSTERS = None


def extra_posters():
    return [(PartnerTransaction, post_partner_txn), (ProfitDistribution, post_profit_distribution), (JobCostEntry, post_job_cost),
            (GSTPayment, post_gst_payment)]


def rebuild_finance():
    """After a full ledger rebuild: re-create the postings that live in finance records."""
    done = {}
    for model, fn in extra_posters():
        n = 0
        for obj in model.objects.all():
            try:
                fn(obj); n += 1
            except Exception:
                log.exception('rebuild %s %s failed', model.__name__, obj.pk)
        done[model.__name__] = n
    for st in JobCostStatus.objects.filter(status__in=['Completed', 'Sold']):
        try:
            total = dec(st.fg_value)
            post_lines('JobComplete', st.job_number, 'Journal', f'FG-{st.job_number}', st.completed_on or date.today(),
                       [(get_ledger('Finished Goods', 'Manufacturing WIP & FG'), total, 0), (get_ledger('Work in Progress', 'Manufacturing WIP & FG'), 0, total)],
                       f'Production complete - {st.job_number}')
        except Exception:
            log.exception('rebuild job completion failed %s', st.job_number)
    from .models import SalesInvoice
    for st in JobCostStatus.objects.filter(status='Sold'):
        inv = SalesInvoice.objects.filter(invoice_number=st.sold_invoice).first()
        if inv:
            post_lines('JobCOGS', inv.pk, 'Journal', f'COGS-{inv.invoice_number}', inv.invoice_date,
                       [(get_ledger('Cost of Goods Sold', 'Direct Expenses'), st.cogs_value, 0), (get_ledger('Finished Goods', 'Manufacturing WIP & FG'), 0, st.cogs_value)],
                       f'Cost of goods sold - {st.job_number}')
    return done
