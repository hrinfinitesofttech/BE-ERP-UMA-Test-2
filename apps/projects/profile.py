"""
Project profile: everything the ERP holds about one project, read from the live tables, in one answer.

Sales (lead, enquiry, quotation and its revisions, customer PO, sales order), planning, design (jobs, part
drawings, BOM), nesting / cutting, purchase, store, production, QC, dispatch and accounts (invoices,
payments), the documents still to be made, the work done per department, and the history.
Nothing is made up: what is not in the ERP comes back empty / 0. Amounts are only sent to people who may see
project amounts (sees_project_amounts).
"""
from django.db.models import Q

from apps.core.models import AuditLog
from apps.crm.models import CustomerPO, Enquiry, FollowUp, Lead, Quotation, SalesOrder
from apps.accounting.models import CustomerReceipt, SalesInvoice
from apps.designer.models import BOMHeader, DesignJob
from apps.nesting.models import DesignPart, NestingWork
from apps.production.models import DispatchOrder, ManufacturingJob, PackingOrder, ProductionEntry, WorkOrder
from apps.purchase.models import PurchaseOrder, PurchaseRequisition
from apps.store.models import GoodsReceiptNote, MaterialIssue, QCInspection

from .models import ProjectDocument, ProjectPlanningRecordStore, ProjectPlanningStage

DONE = {'approved', 'accepted', 'completed', 'complete', 'closed', 'received', 'released', 'done', 'delivered',
        'dispatched', 'paid', 'released_to_production', 'bom_approved', 'converted', 'won', 'issued', 'passed',
        'cut', 'fully received', 'fully_received', 'invoiced'}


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


def build_profile(prj, amounts):
    ids = [x for x in {prj.id, prj.project_number} if x]
    job = prj.job_number or ''
    for_project = Q(project_id__in=ids) | (Q(job_number=job) if job else Q(pk__in=[]))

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
    sales = {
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
    stages = list(ProjectPlanningStage.objects.filter(project_id__in=ids).order_by('stage_number'))
    plan = ProjectPlanningRecordStore.objects.filter(project_id__in=ids).first()
    planning = {
        'saved': bool(plan or stages),
        'stages': [{'name': st.name, 'department': st.department, 'person': st.assigned_employee_name, 'status': st.status,
                    'progress': st.progress, 'start': day(st.start_date), 'end': day(st.end_date)} for st in stages],
    }

    # ---------- DESIGN ----------
    djobs = list(DesignJob.objects.filter(Q(project_id__in=ids) | Q(project_number__in=ids) | (Q(job_number=job) if job else Q(pk__in=[]))))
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
    boms = list(BOMHeader.objects.filter(Q(project_id__in=ids) | Q(design_job_id__in=djob_ids) | (Q(job_number=job) if job else Q(pk__in=[]))))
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
    prs = list(PurchaseRequisition.objects.filter(for_project))
    pos = list(PurchaseOrder.objects.filter(for_project))
    grns = list(GoodsReceiptNote.objects.filter(for_project | Q(po_number__in=[p.po_number for p in pos])))
    issues = list(MaterialIssue.objects.filter(for_project))
    qcs = list(QCInspection.objects.filter(grn_number__in=[g.grn_number for g in grns])) if grns else []
    purchase = {
        'requisitions': [{'number': r.pr_number, 'date': day(r.request_date), 'status': s(r.status), 'items': len(r.items or [])} for r in prs],
        'orders': [{'number': p.po_number, 'date': day(p.date), 'supplier': s(p.supplier_name), 'status': s(p.status),
                    'value': num(p.grand_total) if amounts else 0} for p in pos],
    }
    store = {
        'grns': [{'number': g.grn_number, 'date': day(g.grn_date or g.date), 'po': s(g.po_number), 'supplier': s(g.supplier_name),
                  'status': s(g.status), 'qc': s(g.qc_status)} for g in grns],
        'issues': [{'number': i.issue_number, 'date': day(i.issue_date), 'items': len(i.items or []), 'status': s(i.status)} for i in issues],
        'qc': [{'grn': q.grn_number, 'date': day(q.inspection_date), 'result': s(q.overall_result), 'accepted': num(q.accepted_quantity),
                'rejected': num(q.rejected_quantity)} for q in qcs],
    }

    # ---------- PRODUCTION / DISPATCH ----------
    mjobs = list(ManufacturingJob.objects.filter(Q(project_id__in=ids) | Q(project_number__in=ids) | (Q(job_number=job) if job else Q(pk__in=[]))))
    wos = list(WorkOrder.objects.filter(for_project))
    entries = list(ProductionEntry.objects.filter(job_number=job)) if job else []
    packs = list(PackingOrder.objects.filter(Q(project_id__in=ids) | Q(project_number__in=ids) | (Q(job_number=job) if job else Q(pk__in=[]))))
    dispatches = list(DispatchOrder.objects.filter(job_number=job)) if job else []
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
    accounts = {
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
    def stage_pct(*words):
        hit = [st for st in stages if any(w in (s(st.department) + ' ' + s(st.name)).lower() for w in words)]
        if not hit:
            return None
        return int(round(sum(100 if is_done(st.status) else int(st.progress or 0) for st in hit) / len(hit)))

    sales_steps = [bool(quot), bool(cpo), bool(so)]
    design_done = part_rows['drawingUploaded'] if parts else sum(1 for d in djobs if is_done(d.status) or d.completed_date)
    design_total = len(parts) if parts else len(djobs)
    cut_total = len(parts) if parts else nesting['quantity']
    cut_done = part_rows['cut'] if parts else nesting['done']
    po_received_count = sum(1 for p in pos if po_received(p.status))
    prod_pct = (pct(good, target) if entries and target else 0) or max([m.production_progress or 0 for m in mjobs] or [0]) \
        or pct(sum(1 for w in wos if is_done(w.status)), len(wos))
    departments = [
        {'key': 'sales', 'name': 'Sales / CRM', 'done': sum(sales_steps), 'total': 3, 'note': 'Quotation, customer PO, sales order'},
        {'key': 'planning', 'name': 'Project planning', 'done': sum(1 for st in stages if is_done(st.status)), 'total': len(stages),
         'note': f'{sum(1 for st in stages if is_done(st.status))} of {len(stages)} stages complete' if stages else 'Planning not saved yet'},
        {'key': 'design', 'name': 'Design', 'done': design_done, 'total': design_total,
         'note': (f"{part_rows['drawingUploaded']} of {len(parts)} part drawings uploaded" if parts else f'{design_done} of {len(djobs)} design jobs done')
         + (f", BOM {boms[0].status}" if boms else ', BOM not made')},
        {'key': 'nesting', 'name': 'Nesting / cutting', 'done': cut_done, 'total': cut_total,
         'note': f'{cut_done} of {cut_total} parts cut' if parts else f'{cut_done} of {cut_total} pieces cut'},
        {'key': 'purchase', 'name': 'Purchase', 'done': po_received_count, 'total': len(pos),
         'note': f'{many(len(prs), "requisition")}, {many(len(pos), "PO")}, {po_received_count} received'},
        {'key': 'store', 'name': 'Store', 'done': min(len(grns), len(pos)) if pos else 0, 'total': len(pos),
         'note': f'{len(grns)} GRN, {len(issues)} material issues'},
        {'key': 'production', 'name': 'Production', 'done': prod_pct, 'total': 100,
         'note': f'{good:g} of {target:g} made' if entries else (f'{len(wos)} work orders' if wos else 'Not started')},
        {'key': 'dispatch', 'name': 'QC & dispatch', 'done': 1 if any(is_done(d.status) or d.dispatch_date for d in dispatches) else 0, 'total': 1,
         'note': f'{len(packs)} packing, {len(dispatches)} dispatch' if (packs or dispatches) else 'Not dispatched'},
        {'key': 'accounts', 'name': 'Accounts / payment', 'done': accounts['receivedPercent'], 'total': 100,
         'note': f'{many(len(invoices), "invoice")}, {many(len(receipts), "payment")}'},
    ]
    for d in departments:
        d['percent'] = pct(d['done'], d['total'])
        # a department with nothing to count yet falls back to its planning stage
        if not d['total']:
            sp = stage_pct({'sales': 'sales', 'design': 'design', 'nesting': 'cut', 'purchase': 'purchase', 'store': 'store',
                            'production': 'production', 'dispatch': 'dispatch', 'accounts': 'account', 'planning': 'plan'}[d['key']])
            d['percent'] = sp or 0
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
        step('planning', 'Planning', 'Projects', bool(stages) and all(is_done(st.status) for st in stages),
             day(getattr(plan, 'updated_at', '')), '', planning and departments[1]['note'], active=bool(stages)),
        step('design', 'Design', 'Design', design_total > 0 and design_done >= design_total, '', '', departments[2]['note'], active=design_total > 0),
        step('bom', 'BOM', 'Design', any(is_done(b.status) for b in boms), day(getattr(boms[0], 'release_date', '')) if boms else '',
             boms[0].bom_number if boms else '', s(boms[0].status) if boms else '', active=bool(boms)),
        step('purchase', 'Purchase', 'Purchase', bool(pos) and po_received_count >= len(pos), '', '', departments[4]['note'], active=bool(prs or pos)),
        step('cutting', 'Nesting / cutting', 'Nesting', cut_total > 0 and cut_done >= cut_total, '', '', departments[3]['note'], active=bool(works)),
        step('production', 'Production', 'Production', prod_pct >= 100, '', '', departments[6]['note'], active=bool(wos or entries or mjobs)),
        step('dispatch', 'Dispatch', 'Dispatch', departments[7]['done'] == 1, day(dispatches[0].dispatch_date) if dispatches else '',
             dispatches[0].dispatch_number if dispatches else '', active=bool(packs)),
        step('invoice', 'Invoice', 'Accounts', bool(invoices), day(invoices[0].invoice_date) if invoices else '', invoices[0].invoice_number if invoices else ''),
        step('payment', 'Payment', 'Accounts', accounts['receivedPercent'] >= 100, receipts[-1]['date'] if receipts else '', '',
             f"{accounts['receivedPercent']}% received", active=bool(receipts)),
    ]

    # ---------- STILL TO BE MADE ----------
    pending = []
    def need(cond, name, dept, note=''):
        if cond:
            pending.append({'name': name, 'department': dept, 'note': note})
    need(not quot, 'Quotation', 'Sales', 'No quotation is linked to this project')
    need(not cpo, 'Customer PO', 'Sales', 'No customer PO is linked')
    need(bool(cpo) and not sales['customerPo']['hasDocument'], 'Customer PO copy', 'Sales', 'The PO document is not attached')
    need(not so, 'Sales order', 'Sales')
    need(not stages, 'Project planning', 'Projects', 'Planning is not saved')
    need(not djobs, 'Design job', 'Design')
    need(part_rows['designPending'] > 0, f"{part_rows['designPending']} part drawings", 'Design', 'Listed parts without a drawing')
    need(bool(djobs) and not boms, 'BOM', 'Design')
    need(bool(boms) and not any(is_done(b.status) for b in boms), 'BOM approval', 'Design')
    need(bool(boms) and not prs, 'Purchase requisition', 'Purchase', 'BOM made but no material requested')
    need(bool(prs) and not pos, 'Purchase order', 'Purchase', 'Requisition raised but no PO placed')
    open_pos = [p.po_number for p in pos if not po_received(p.status) and p.po_number not in {g.po_number for g in grns}]
    need(bool(open_pos), f'GRN for {len(open_pos)} PO', 'Store', ', '.join(open_pos[:5]))
    need(bool(pos or boms) and not issues, 'Material issue', 'Store', 'No material issued to the job')
    need(not wos and not mjobs, 'Work order', 'Production')
    need(not packs and not dispatches, 'Packing / dispatch', 'Dispatch')
    need(not invoices, 'Invoice', 'Accounts')
    need(bool(invoices or order_value) and accounts['receivedPercent'] < 100, 'Payment', 'Accounts',
         f"{100 - accounts['receivedPercent']}% still to be received")

    # ---------- HISTORY ----------
    refs = set(ids) | {job} | {x for x in [
        getattr(quot, 'id', ''), getattr(quot, 'quotation_number', ''), getattr(cpo, 'id', ''), getattr(cpo, 'po_number', ''),
        getattr(so, 'id', ''), getattr(so, 'sales_order_number', ''), getattr(enquiry, 'id', ''), getattr(lead, 'id', '')] if x}
    refs |= set(djob_ids) | {b.bom_number for b in boms} | {r.pr_number for r in prs} | {p.po_number for p in pos} \
        | {g.grn_number for g in grns} | {i.issue_number for i in issues} | set(inv_nos) | {w.number for w in works}
    refs.discard('')
    text_q = Q()
    for r in [prj.project_number, job]:
        if r:
            text_q |= Q(notes__icontains=r)
    logs = AuditLog.objects.filter(Q(record_id__in=list(refs)) | text_q).order_by('-timestamp')[:300]
    history = [{'when': s(a.timestamp)[:16].replace('T', ' '), 'who': s(a.user_name), 'action': s(a.action), 'module': s(a.module),
                'page': s(a.page), 'record': s(a.record_id), 'note': s(a.notes)[:240]} for a in logs]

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
