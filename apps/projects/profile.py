"""
Project profile: everything the ERP holds about one project, read from the live tables, in one answer.

Sales (lead, enquiry, quotation and its revisions, customer PO, sales order), planning, design (jobs, part
drawings, BOM), nesting / cutting, purchase, store, production, QC, dispatch and accounts (invoices,
payments), the documents still to be made, the work done per department, and the history.
Nothing is made up: what is not in the ERP comes back empty / 0. Amounts are only sent to people who may see
project amounts (sees_project_amounts).
"""
import re

from django.db.models import Q

from apps.core.models import AuditLog, Notification
from apps.crm.models import CustomerPO, Enquiry, FollowUp, Lead, Quotation, SalesOrder
from apps.accounting.models import CustomerReceipt, SalesInvoice
from apps.accounting.finance_models import JobCostEntry, JobCostStatus
from apps.designer.models import BOMHeader, DesignJob
from apps.nesting.models import DesignPart, NestingWork
from apps.production.models import DispatchOrder, ManufacturingJob, PackingOrder, ProductionEntry, ProductionMaterialRequest, WorkOrder
from apps.purchase.models import PurchaseOrder, PurchaseRequisition, RequestForQuotation
from apps.store.models import GoodsReceiptNote, MaterialIssue, MaterialReturn, QCInspection, StockLedgerEntry

from .models import ProjectDocument, ProjectPlanningRecordStore, ProjectPlanningStage

DONE = {'approved', 'accepted', 'completed', 'complete', 'closed', 'received', 'released', 'done', 'delivered',
        'dispatched', 'paid', 'released_to_production', 'bom_approved', 'converted', 'won', 'issued', 'passed',
        'cut', 'fully received', 'fully_received', 'invoiced', 'fully issued', 'fully_issued'}


def s(v):
    return '' if v is None else str(v)


def day(v):
    return s(v)[:10]


def num(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def many(n, word, plural=None):
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def is_done(status):
    return s(status).strip().lower() in DONE


RECEIVED = {'received', 'closed', 'completed', 'complete', 'delivered', 'fully received', 'fully_received'}


def po_received(status):
    """A purchase order counts only when its material came in (an approved PO is not received yet)."""
    return s(status).strip().lower() in RECEIVED


def pct(done, total):
    return int(round(100.0 * done / total)) if total else 0


def job_variants(*values):
    """
    The ways one job number is written across the ERP: "UTF -25-98", "UTF-25-098", "UTF-25-98" are the same job.
    Returns every spelling of each value (prefix with or without a space, numbers with or without leading zeros).
    """
    out = set()
    for v in values:
        v = s(v).strip()
        if not v:
            continue
        out.add(v)
        m = re.fullmatch(r'([A-Za-z]+)\s*-?\s*(\d+)\s*-\s*(\d+)', v)
        if not m:
            continue
        pre, year, no = m.group(1).upper(), m.group(2), str(int(m.group(3)))
        for sep in ('-', ' -', ' - ', '- '):
            for n in {no, no.zfill(3)}:
                out.add(f'{pre}{sep}{year}-{n}')
    return sorted(out)


def pick(d, *keys):
    """A value from a stored JSON record, written camelCase or snake_case."""
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ''):
            return d.get(k)
    return None


def build_profile(prj, amounts):
    ids = [x for x in {prj.id, prj.project_number} if x]
    job = prj.job_number or ''
    # every spelling of the job and project number ("UTF -25-98" = "UTF-25-098")
    jobs = job_variants(job, prj.project_number) if job else job_variants(prj.project_number)
    for_project = Q(project_id__in=ids) | Q(job_number__in=jobs)

    # ---------- SALES: customer PO, sales order, quotation, enquiry, lead ----------
    cpo = CustomerPO.objects.filter(po_number=prj.customer_po_number).first() if prj.customer_po_number else None
    so = (SalesOrder.objects.filter(sales_order_number=prj.sales_order_number).first() if prj.sales_order_number else None) \
        or SalesOrder.objects.filter(for_project).first() \
        or (SalesOrder.objects.filter(customer_po_number=prj.customer_po_number).first() if prj.customer_po_number else None)
    if not cpo and so and so.customer_po_number:
        cpo = CustomerPO.objects.filter(po_number=so.customer_po_number).first()
    linked = prj.linked_records if isinstance(prj.linked_records, dict) else {}
    q_refs = [x for x in [getattr(cpo, 'quotation_number', ''), getattr(cpo, 'quotation_id', ''), getattr(so, 'quotation_number', ''),
                          getattr(so, 'quotation_id', ''), linked.get('quotationNumber'), linked.get('quotationId')] if x]
    quot = Quotation.objects.filter(Q(quotation_number__in=q_refs) | Q(id__in=q_refs)).first() if q_refs else None
    enquiry = None
    if quot:
        enquiry = (Enquiry.objects.filter(id=quot.enquiry_id).first() if quot.enquiry_id else None) \
            or Enquiry.objects.filter(quotation_id=quot.id).first()
    lead_id = (quot.lead_id if quot and quot.lead_id else '') or (enquiry.lead_id if enquiry and enquiry.lead_id else '')
    lead = Lead.objects.filter(id=lead_id).first() if lead_id else None
    follow_ups = FollowUp.objects.filter(
        Q(quotation_id=quot.id if quot else '-') | Q(enquiry_id=enquiry.id if enquiry else '-') | Q(lead_or_customer_id=lead.id if lead else '-'))
    quotations = []
    if quot:
        revs = quot.revisions if isinstance(quot.revisions, list) else []
        quotations.append({
            'number': quot.quotation_number, 'date': day(quot.date), 'status': s(quot.status),
            'revision': s(quot.current_revision), 'revisionCount': len(revs),
            'value': num(quot.grand_total) if amounts else 0, 'approvedBy': s(quot.approved_by),
            'revisions': [{'revision': s(r.get('revisionNumber') or r.get('revision') or r.get('rev')),
                           'date': day(r.get('date') or r.get('createdAt')),
                           'value': num(r.get('grandTotal') or r.get('grand_total')) if amounts else 0,
                           'note': s(r.get('changeNote') or r.get('notes') or r.get('remarks'))[:120]} for r in revs if isinstance(r, dict)],
        })
    source = s(linked.get('source'))
    sales = {
        'imported': {'source': source, 'row': s(linked.get('sheetRow')), 'jobNo': s(linked.get('sheetJobNo'))} if source else None,
        'lead': {'number': lead.lead_no, 'date': day(lead.created_at), 'source': s(lead.source), 'salesPerson': s(lead.assigned_sales_person_name)} if lead else None,
        'enquiry': {'number': enquiry.enquiry_no, 'date': day(enquiry.enquiry_date or enquiry.created_at), 'requirement': s(enquiry.requirement)[:200],
                    'status': s(enquiry.status)} if enquiry else None,
        'quotations': quotations,
        'followUps': follow_ups.count(),
        'customerPo': {'number': cpo.po_number, 'date': day(cpo.po_date), 'value': num(cpo.po_value or cpo.po_amount) if amounts else 0,
                       'paymentTerms': s(cpo.payment_terms), 'hasDocument': bool(cpo.po_document_url or cpo.attachment_url),
                       'document': s(cpo.po_document_url or cpo.attachment_url) if (cpo.po_document_url or cpo.attachment_url or '').startswith('/api/') else ''} if cpo else None,
        'salesOrder': {'number': so.sales_order_number, 'date': day(so.order_date), 'status': s(so.status),
                       'value': num(so.order_value or so.grand_total) if amounts else 0} if so else None,
    }

    # ---------- PLANNING ----------
    plan = ProjectPlanningRecordStore.objects.filter(project_id__in=ids).first()
    # the plan made on the Project Planning screen (its tasks), else the older planning stages
    tasks = [t for t in ((plan.data or {}).get('tasks') or [] if plan else []) if isinstance(t, dict)]
    if tasks:
        stages = [{'name': s(pick(t, 'taskName', 'task_name', 'name')), 'department': s(pick(t, 'department')),
                   'person': ', '.join(s(x) for x in (pick(t, 'assignedPersons', 'assigned_persons') or []) if x),
                   'status': s(pick(t, 'status') or 'pending'), 'progress': int(num(pick(t, 'progressPercent', 'progress_percent'))),
                   'start': day(pick(t, 'startDate', 'start_date')), 'end': day(pick(t, 'endDate', 'end_date')),
                   'stage': s(pick(t, 'stageReached', 'stage_reached')), 'remarks': s(pick(t, 'workDoneDetails', 'remarks'))[:160],
                   'updated': day(pick(t, 'lastUpdatedDate', 'last_updated_date'))} for t in tasks]
    else:
        stages = [{'name': st.name, 'department': st.department, 'person': st.assigned_employee_name, 'status': st.status,
                   'progress': st.progress, 'start': day(st.start_date), 'end': day(st.end_date), 'stage': '', 'remarks': '', 'updated': ''}
                  for st in ProjectPlanningStage.objects.filter(project_id__in=ids).order_by('stage_number')]
    planning = {
        'saved': bool(plan or stages),
        'number': s(getattr(plan, 'planning_number', '') or getattr(plan, 'id', '')),
        'updatedBy': s(getattr(plan, 'updated_by', '')), 'updatedAt': day(getattr(plan, 'updated_at', '')),
        'stages': stages,
    }

    # ---------- DESIGN ----------
    djobs = list(DesignJob.objects.filter(Q(project_id__in=ids) | Q(project_number__in=ids) | Q(job_number__in=jobs)))
    djob_ids = [d.id for d in djobs]
    parts = list(DesignPart.objects.filter(design_job_id__in=djob_ids).prefetch_related('lines__work'))
    part_rows = {'total': len(parts), 'drawingUploaded': 0, 'designPending': 0, 'cut': 0, 'cutting': 0}
    for p in parts:
        live = [l for l in p.lines.all() if l.work.status != NestingWork.CANCELLED]
        cut = sum(l.done_qty for l in live)
        if p.file_url:
            part_rows['drawingUploaded'] += 1
        else:
            part_rows['designPending'] += 1
        if cut >= p.quantity and p.quantity:
            part_rows['cut'] += 1
        elif live:
            part_rows['cutting'] += 1
    boms = list(BOMHeader.objects.filter(Q(project_id__in=ids) | Q(design_job_id__in=djob_ids + jobs) | Q(job_number__in=jobs)))
    design = {
        'jobs': [{'number': d.design_job_number, 'title': s(d.drawing_title), 'designer': s(d.assigned_designer), 'status': s(d.status),
                  'files': len(d.attachments or []) + (1 if d.file_url else 0), 'completed': day(d.completed_date or d.approved_date)} for d in djobs],
        'parts': part_rows,
        'boms': [{'number': b.bom_number, 'revision': s(b.active_revision), 'status': s(b.status), 'items': b.total_items,
                  'weightKg': num(b.total_weight_kg)} for b in boms],
    }

    # ---------- NESTING / CUTTING ----------
    works = list(NestingWork.objects.filter(Q(project_id__in=ids) | Q(design_job_id__in=djob_ids)).exclude(status=NestingWork.CANCELLED))
    nesting = {
        'works': [{'number': w.number, 'task': s(w.task_name), 'quantity': w.quantity, 'done': w.done_qty, 'status': w.status,
                   'date': day(w.done_at or w.decided_at or w.requested_at)} for w in works],
        'quantity': sum(w.quantity for w in works), 'done': sum(min(w.done_qty, w.quantity) for w in works),
    }

    # ---------- PURCHASE / STORE ----------
    prs = list(PurchaseRequisition.objects.filter(for_project | Q(job_code__in=jobs)))
    rfqs = list(RequestForQuotation.objects.filter(Q(project_id__in=ids) | Q(pr_id__in=[r.id for r in prs])))
    pos = list(PurchaseOrder.objects.filter(for_project))
    grns = list(GoodsReceiptNote.objects.filter(for_project | Q(po_number__in=[p.po_number for p in pos])))
    issues = list(MaterialIssue.objects.filter(for_project | Q(issue_number__in=jobs)))
    requests = list(ProductionMaterialRequest.objects.filter(for_project | Q(request_number__in=jobs)))
    returns = list(MaterialReturn.objects.filter(for_project))
    qcs = list(QCInspection.objects.filter(grn_number__in=[g.grn_number for g in grns])) if grns else []
    moved = list(StockLedgerEntry.objects.filter(reference_number__in=jobs + [i.issue_number for i in issues] + [r.return_number for r in returns]
                                                 + [g.grn_number for g in grns]).order_by('date', 'created_at'))
    purchase = {
        'requisitions': [{'number': r.pr_number, 'date': day(r.request_date), 'status': s(r.status), 'items': len(r.items or [])} for r in prs],
        'rfqs': [{'number': r.rfq_number, 'date': day(r.rfq_date or r.created_at), 'subject': s(r.subject)[:120], 'status': s(r.status),
                  'suppliers': len([x for x in (r.suppliers or []) if isinstance(x, dict) and (x.get('supplier_name') or x.get('supplierName'))])
                  or (1 if r.supplier_name else 0)} for r in rfqs],
        'orders': [{'number': p.po_number, 'date': day(p.date), 'supplier': s(p.supplier_name), 'status': s(p.status),
                    'value': num(p.grand_total) if amounts else 0} for p in pos],
    }
    store = {
        'grns': [{'number': g.grn_number, 'date': day(g.grn_date or g.date), 'po': s(g.po_number), 'supplier': s(g.supplier_name),
                  'status': s(g.status), 'qc': s(g.qc_status)} for g in grns],
        'issues': [{'number': i.issue_number, 'date': day(i.issue_date), 'items': len(i.items or []), 'status': s(i.status)} for i in issues]
        + [{'number': r.request_number, 'date': day(r.request_date or r.created_at), 'items': len(r.items or []), 'status': s(r.status)}
           for r in requests if r.request_number not in {i.issue_number for i in issues}],
        'returns': [{'number': r.return_number, 'date': day(r.return_date or r.created_at), 'items': len(r.items or []), 'by': s(r.returned_by),
                     'status': s(r.status)} for r in returns],
        'moves': [{'date': day(m.date or m.created_at), 'type': s(m.transaction_type), 'ref': s(m.reference_number), 'item': s(m.item_name or m.item_code),
                   'in': num(m.inward_quantity), 'out': num(m.outward_quantity), 'by': s(m.performed_by)} for m in moved],
        'qc': [{'grn': q.grn_number, 'date': day(q.inspection_date), 'result': s(q.overall_result), 'accepted': num(q.accepted_quantity),
                'rejected': num(q.rejected_quantity)} for q in qcs],
    }

    # ---------- PRODUCTION / DISPATCH ----------
    mjobs = list(ManufacturingJob.objects.filter(Q(project_id__in=ids) | Q(project_number__in=ids) | Q(job_number__in=jobs)))
    wos = list(WorkOrder.objects.filter(for_project))
    entries = list(ProductionEntry.objects.filter(job_number__in=jobs))
    packs = list(PackingOrder.objects.filter(Q(project_id__in=ids) | Q(project_number__in=ids) | Q(job_number__in=jobs)))
    dispatches = list(DispatchOrder.objects.filter(job_number__in=jobs))
    target = sum(num(w.production_quantity) for w in wos) or num(prj.quantity)
    good = sum(num(e.good_quantity) for e in entries)
    production = {
        'jobs': [{'number': m.job_number, 'status': s(m.status), 'progress': m.production_progress, 'manager': s(m.production_manager)} for m in mjobs],
        'workOrders': [{'number': w.work_order_number, 'status': s(w.status), 'quantity': num(w.production_quantity),
                        'start': day(w.actual_start_date or w.planned_start_date), 'end': day(w.actual_end_date or w.planned_end_date)} for w in wos],
        'entries': len(entries), 'produced': good, 'target': target,
    }
    dispatch = {
        'packing': [{'number': p.packing_number, 'date': day(p.packing_date), 'status': s(p.status), 'packed': num(p.packed_quantity)} for p in packs],
        'dispatches': [{'number': d.dispatch_number, 'date': day(d.dispatch_date), 'status': s(d.status), 'vehicle': s(d.vehicle_number),
                        'invoice': s(d.invoice_number)} for d in dispatches],
    }

    # ---------- ACCOUNTS ----------
    so_nos = [x for x in [prj.sales_order_number, getattr(so, 'sales_order_number', '')] if x]
    invoices = list(SalesInvoice.objects.filter(for_project | Q(sales_order_number__in=so_nos)
                                                | (Q(customer_po_number=prj.customer_po_number) if prj.customer_po_number else Q(pk__in=[]))))
    inv_nos = [i.invoice_number for i in invoices]
    receipts = []
    for r in CustomerReceipt.objects.filter(customer_name__iexact=prj.customer_name) if prj.customer_name else []:
        alloc = [a for a in (r.allocations or []) if isinstance(a, dict) and s(a.get('invoiceNumber') or a.get('invoice_number')) in inv_nos]
        if r.sales_invoice_number in inv_nos:
            amt = num(r.amount_paid or r.amount)
        elif alloc:
            amt = sum(num(a.get('amount') or a.get('allocatedAmount')) for a in alloc)
        elif prj.customer_po_number and prj.customer_po_number in (s(r.remarks) + s(r.reference_number)):
            amt = num(r.amount_paid or r.amount)  # an advance against this project's PO
        else:
            continue
        receipts.append({'number': r.receipt_number, 'date': day(r.receipt_date or r.date), 'mode': s(r.payment_mode), 'amount': amt})
    order_value = num(prj.order_value) or num(getattr(so, 'order_value', 0)) or num(getattr(so, 'grand_total', 0)) \
        or num(getattr(cpo, 'po_value', 0)) or num(getattr(cpo, 'po_amount', 0))
    invoiced = sum(num(i.grand_total) for i in invoices)
    received = sum(r['amount'] for r in receipts)
    costs = list(JobCostEntry.objects.filter(Q(job_number__in=jobs) | Q(project_id__in=ids)).order_by('entry_date', 'id'))
    cost_state = JobCostStatus.objects.filter(job_number__in=jobs).first()
    by_kind = {}
    for c in costs:
        if not c.is_estimate:
            by_kind[c.kind] = by_kind.get(c.kind, 0.0) + num(c.amount)
    accounts = {
        'jobCost': {
            'status': s(getattr(cost_state, 'status', '')),
            'total': sum(by_kind.values()) if amounts else 0,
            'byKind': [{'kind': k, 'amount': v if amounts else 0} for k, v in sorted(by_kind.items())],
            'entries': [{'number': c.entry_no, 'date': day(c.entry_date), 'kind': c.kind, 'description': s(c.description)[:120],
                         'estimate': c.is_estimate, 'amount': num(c.amount) if amounts else 0} for c in costs],
        },
        'orderValue': order_value if amounts else 0,
        'invoiced': invoiced if amounts else 0,
        'received': received if amounts else 0,
        'outstanding': max(0.0, (invoiced or order_value) - received) if amounts else 0,
        'receivedPercent': pct(received, order_value or invoiced),
        'invoices': [{'number': i.invoice_number, 'date': day(i.invoice_date), 'status': s(i.payment_status or i.status),
                      'value': num(i.grand_total) if amounts else 0} for i in invoices],
        'receipts': [dict(r, amount=r['amount'] if amounts else 0) for r in receipts],
        'amountsShown': amounts,
    }

    documents = [{'name': d.document_name, 'type': s(d.type), 'version': s(d.version), 'by': s(d.uploaded_by), 'department': s(d.department),
                  'date': day(d.upload_date or d.created_at), 'url': s(d.file_url) if s(d.file_url).startswith('/api/') else ''}
                 for d in ProjectDocument.objects.filter(for_project).order_by('-created_at')]

    # ---------- WORK DONE PER DEPARTMENT ----------
    def plan_tasks(*words):
        """The plan's tasks of a department: (percent, tasks done, tasks), or None when the plan has none."""
        hit = [st for st in stages if any(w in (s(st['department']) + ' ' + s(st['name'])).lower() for w in words)]
        if not hit:
            return None
        done = sum(1 for st in hit if is_done(st['status']))
        return int(round(sum(100 if is_done(st['status']) else int(st['progress'] or 0) for st in hit) / len(hit))), done, len(hit)

    sales_steps = [bool(quot), bool(cpo), bool(so)]
    design_done = part_rows['drawingUploaded'] if parts else sum(1 for d in djobs if is_done(d.status) or d.completed_date)
    design_total = len(parts) if parts else len(djobs)
    cut_total = len(parts) if parts else nesting['quantity']
    cut_done = part_rows['cut'] if parts else nesting['done']
    po_received_count = sum(1 for p in pos if po_received(p.status))
    issued = [i for i in issues if is_done(i.status)] + [r for r in requests if is_done(r.status) and r.request_number not in {i.issue_number for i in issues}]
    issue_total = len(store['issues'])
    plan_done = sum(1 for st in stages if is_done(st['status']))
    prod_pct = (pct(good, target) if entries and target else 0) or max([m.production_progress or 0 for m in mjobs] or [0]) \
        or pct(sum(1 for w in wos if is_done(w.status)), len(wos))
    departments = [
        {'key': 'sales', 'name': 'Sales / CRM', 'done': sum(sales_steps), 'total': 3, 'note': 'Quotation, customer PO, sales order'},
        {'key': 'planning', 'name': 'Project planning', 'done': plan_done, 'total': len(stages),
         'note': f'{plan_done} of {len(stages)} tasks complete' + (f" ({planning['number']})" if planning['number'] else '') if stages
         else ('Plan saved without tasks' if plan else 'Planning not saved yet')},
        {'key': 'design', 'name': 'Design', 'done': design_done, 'total': design_total,
         'note': (f"{part_rows['drawingUploaded']} of {len(parts)} part drawings uploaded" if parts else f'{design_done} of {len(djobs)} design jobs done')
         + (f", BOM {boms[0].status}" if boms else ', BOM not made')},
        {'key': 'nesting', 'name': 'Nesting / cutting', 'done': cut_done, 'total': cut_total,
         'note': f'{cut_done} of {cut_total} parts cut' if parts else f'{cut_done} of {cut_total} pieces cut'},
        {'key': 'purchase', 'name': 'Purchase', 'done': po_received_count, 'total': len(pos),
         'note': f'{many(len(prs), "requisition")}, {many(len(rfqs), "RFQ")}, {many(len(pos), "PO")}, {po_received_count} received'},
        {'key': 'store', 'name': 'Store', 'done': (min(len(grns), len(pos)) if pos else 0) + len(issued), 'total': len(pos) + issue_total,
         'note': f'{len(grns)} GRN, {many(issue_total, "material issue")} ({len(issued)} issued), {many(len(returns), "return")}'},
        {'key': 'production', 'name': 'Production', 'done': prod_pct, 'total': 100 if (entries or wos or mjobs) else 0,
         'note': f'{good:g} of {target:g} made' if entries else (f'{len(wos)} work orders' if wos else 'Not started')},
        {'key': 'dispatch', 'name': 'QC & dispatch', 'done': 1 if any(is_done(d.status) or d.dispatch_date for d in dispatches) else 0,
         'total': 1 if (packs or dispatches) else 0,
         'note': f'{len(packs)} packing, {len(dispatches)} dispatch' if (packs or dispatches) else 'Not dispatched'},
        {'key': 'accounts', 'name': 'Accounts / payment', 'done': accounts['receivedPercent'], 'total': 100,
         'note': f'{many(len(invoices), "invoice")}, {many(len(receipts), "payment")}'},
    ]
    words = {'sales': ('sales',), 'design': ('design', 'drawing'), 'nesting': ('cut', 'nesting', 'laser', 'plasma'),
             'purchase': ('purchase',), 'store': ('store',), 'production': ('production', 'fabricat', 'weld', 'assembl', 'paint', 'machin', 'roll'),
             'dispatch': ('dispatch', 'qc', 'quality', 'inspection', 'pack'), 'accounts': ('account', 'payment', 'invoice'), 'planning': ('plan',)}
    for d in departments:
        d['percent'] = pct(d['done'], d['total'])
        d['fromPlan'] = False
        # a department with nothing of its own in the ERP yet shows the progress of its tasks in the project plan
        if not d['total'] and d['key'] != 'planning':
            got = plan_tasks(*words[d['key']])
            if got:
                d['percent'], done, n = got
                d['note'] = f'{done} of {n} task{"" if n == 1 else "s"} complete in the project plan'
                d['fromPlan'] = True
    overall = int(round(sum(d['percent'] for d in departments) / len(departments)))

    # ---------- JOURNEY: each step with its date ----------
    def step(key, label, dept, done, date='', ref='', note='', active=False):
        return {'key': key, 'label': label, 'department': dept, 'status': 'done' if done else ('active' if active else 'pending'),
                'date': date, 'ref': ref, 'note': note}
    journey = [
        step('lead', 'Lead', 'Sales', bool(lead), day(getattr(lead, 'created_at', '')), getattr(lead, 'lead_no', '')),
        step('enquiry', 'Enquiry', 'Sales', bool(enquiry), day(getattr(enquiry, 'enquiry_date', '') or getattr(enquiry, 'created_at', '')),
             getattr(enquiry, 'enquiry_no', '')),
        step('quotation', 'Quotation', 'Sales', bool(quot), day(getattr(quot, 'date', '')), getattr(quot, 'quotation_number', ''),
             f"Rev {quot.current_revision}, {s(quot.status)}" if quot else ''),
        step('po', 'Customer PO received', 'Sales', bool(cpo), day(getattr(cpo, 'po_date', '')), getattr(cpo, 'po_number', '')),
        step('so', 'Sales order', 'Sales', bool(so), day(getattr(so, 'order_date', '')), getattr(so, 'sales_order_number', '')),
        step('project', 'Project created', 'Projects', True, day(prj.created_at or prj.start_date), prj.project_number),
        step('planning', 'Planning', 'Projects', bool(stages) and all(is_done(st['status']) for st in stages),
             day(getattr(plan, 'updated_at', '')), planning['number'], departments[1]['note'], active=bool(stages or plan)),
        step('design', 'Design', 'Design', design_total > 0 and design_done >= design_total, '', '', departments[2]['note'], active=design_total > 0),
        step('bom', 'BOM', 'Design', any(is_done(b.status) for b in boms), day(getattr(boms[0], 'release_date', '')) if boms else '',
             boms[0].bom_number if boms else '', s(boms[0].status) if boms else '', active=bool(boms)),
        step('purchase', 'Purchase', 'Purchase', bool(pos) and po_received_count >= len(pos), '', '', departments[4]['note'], active=bool(prs or rfqs or pos)),
        step('store', 'Material issued', 'Store', bool(issued) and len(issued) >= issue_total, store['issues'][0]['date'] if store['issues'] else '',
             store['issues'][0]['number'] if store['issues'] else '', departments[5]['note'], active=bool(store['issues'] or grns)),
        step('cutting', 'Nesting / cutting', 'Nesting', cut_total > 0 and cut_done >= cut_total, '', '', departments[3]['note'], active=bool(works)),
        step('production', 'Production', 'Production', departments[6]['percent'] >= 100, '', '', departments[6]['note'],
             active=bool(wos or entries or mjobs) or departments[6]['percent'] > 0),
        step('dispatch', 'QC & dispatch', 'Dispatch', departments[7]['percent'] >= 100, day(dispatches[0].dispatch_date) if dispatches else '',
             dispatches[0].dispatch_number if dispatches else '', departments[7]['note'], active=bool(packs) or departments[7]['percent'] > 0),
        step('invoice', 'Invoice', 'Accounts', bool(invoices), day(invoices[0].invoice_date) if invoices else '', invoices[0].invoice_number if invoices else ''),
        step('payment', 'Payment', 'Accounts', accounts['receivedPercent'] >= 100, receipts[-1]['date'] if receipts else '', '',
             f"{accounts['receivedPercent']}% received", active=bool(receipts)),
    ]

    # ---------- STILL TO BE MADE ----------
    pending = []
    def need(cond, name, dept, note=''):
        if cond:
            pending.append({'name': name, 'department': dept, 'note': note})
    old = ' (old project imported from the job list)' if source else ''
    need(not quot, 'Quotation', 'Sales', 'No quotation is linked to this project' + old)
    need(not cpo, 'Customer PO', 'Sales', 'No customer PO is linked')
    need(bool(cpo) and not sales['customerPo']['hasDocument'], 'Customer PO copy', 'Sales', 'The PO document is not attached')
    need(not so, 'Sales order', 'Sales')
    need(not stages and not plan, 'Project planning', 'Projects', 'Planning is not saved')
    need(not djobs, 'Design job', 'Design')
    need(part_rows['designPending'] > 0, f"{part_rows['designPending']} part drawings", 'Design', 'Listed parts without a drawing')
    need(bool(djobs) and not boms, 'BOM', 'Design')
    need(bool(boms) and not any(is_done(b.status) for b in boms), 'BOM approval', 'Design')
    need(bool(boms) and not prs, 'Purchase requisition', 'Purchase', 'BOM made but no material requested')
    need(bool(prs) and not pos, 'Purchase order', 'Purchase', 'Requisition raised but no PO placed' + (' (RFQ sent)' if rfqs else ''))
    open_pos = [p.po_number for p in pos if not po_received(p.status) and p.po_number not in {g.po_number for g in grns}]
    need(bool(open_pos), f'GRN for {len(open_pos)} PO', 'Store', ', '.join(open_pos[:5]))
    need(bool(pos or boms) and not issue_total, 'Material issue', 'Store', 'No material issued to the job')
    need(not wos and not mjobs and not departments[6]['percent'], 'Work order', 'Production')
    need(not packs and not dispatches and departments[7]['percent'] < 100, 'Packing / dispatch', 'Dispatch')
    need(not invoices, 'Invoice', 'Accounts')
    need(bool(invoices or order_value) and accounts['receivedPercent'] < 100, 'Payment', 'Accounts',
         f"{100 - accounts['receivedPercent']}% still to be received")

    # ---------- HISTORY ----------
    refs = set(ids) | {job} | {x for x in [
        getattr(quot, 'id', ''), getattr(quot, 'quotation_number', ''), getattr(cpo, 'id', ''), getattr(cpo, 'po_number', ''),
        getattr(so, 'id', ''), getattr(so, 'sales_order_number', ''), getattr(enquiry, 'id', ''), getattr(lead, 'id', '')] if x}
    refs |= set(djob_ids) | {b.bom_number for b in boms} | {r.pr_number for r in prs} | {p.po_number for p in pos} \
        | {g.grn_number for g in grns} | {i.issue_number for i in issues} | set(inv_nos) | {w.number for w in works} | set(jobs) \
        | {r.rfq_number for r in rfqs} | {r.return_number for r in returns} | {r.request_number for r in requests}
    refs.discard('')
    text_q = Q()
    for r in jobs:
        text_q |= Q(notes__icontains=r)
    # "UTF-25-098" must not also find "UTF-25-0980"
    mentions = re.compile('(?:' + '|'.join(re.escape(r) for r in jobs) + r')(?!\d)', re.I) if jobs else None
    names = lambda text: bool(mentions and mentions.search(s(text)))
    logs = [a for a in AuditLog.objects.filter(Q(record_id__in=list(refs)) | text_q).order_by('-timestamp')[:300]
            if a.record_id in refs or names(a.notes)]
    history = [{'when': s(a.timestamp)[:16].replace('T', ' '), 'who': s(a.user_name), 'action': s(a.action), 'module': s(a.module),
                'page': s(a.page), 'record': s(a.record_id), 'note': s(a.notes)[:240]} for a in logs]
    # what the departments were told about this project (uploads, approvals, cutting, issues…)
    told = Q()
    for r in jobs:
        told |= Q(title__icontains=r) | Q(message__icontains=r)
    for n in [n for n in Notification.objects.filter(told).order_by('-timestamp')[:200] if names(n.title) or names(n.message)]:
        history.append({'when': s(n.timestamp)[:16].replace('T', ' '), 'who': '', 'action': s(n.title)[:80], 'module': s(n.department),
                        'page': s(n.link_url), 'record': '', 'note': s(n.message)[:240]})
    history.sort(key=lambda h: h['when'], reverse=True)

    return {
        'project': {
            'id': prj.id, 'projectNumber': prj.project_number, 'jobNumber': job, 'customerName': prj.customer_name,
            'productName': prj.product_name, 'quantity': prj.quantity, 'unit': prj.unit, 'status': prj.current_status,
            'priority': prj.priority, 'manager': prj.project_manager_name, 'startDate': day(prj.start_date),
            'deliveryDate': day(prj.target_delivery_date), 'deliveredOn': day(prj.actual_delivery_date),
            'customerPoNumber': prj.customer_po_number, 'salesOrderNumber': prj.sales_order_number,
            'orderValue': order_value if amounts else 0,
        },
        'overall': overall,
        'departments': departments,
        'journey': journey,
        'pending': pending,
        'sales': sales,
        'planning': planning,
        'design': design,
        'nesting': nesting,
        'purchase': purchase,
        'store': store,
        'production': production,
        'dispatch': dispatch,
        'accounts': accounts,
        'documents': documents,
        'history': history,
    }
