"""Automatic Lead status & lifecycle synchronization across CRM -> Project.

Tracks exact ID relationships (never loose company-name guesses):
  Lead <- Enquiry <- Quotation <- CustomerPO <- SalesOrder <- ProjectJobMaster
with a safe fallback to Lead.converted_customer_id ONLY when a single active lead
owns that customer_id.
"""
import logging
from collections import defaultdict
from django.db.models import Q
from django.db.models.signals import post_save

log = logging.getLogger(__name__)

# Status precedence used when computing the furthest reached lifecycle stage.
STAGE_RANK = {
    'new': 1,
    'not_connected': 2,
    'connected': 3,
    'contacted': 3,
    'follow_up': 4,
    'qualified': 5,
    'on_hold': 5,
    'requirement_received': 10,
    'enquiry_created': 10,
    'quotation_pending': 15,
    'quotation_rejected': 18,
    'quotation_generated': 20,
    'quotation_sent': 25,
    'negotiation': 26,
    'po_received': 30,
    'order_confirmed': 35,
    'won': 35,
    'project_created': 40,
    'project_in_design': 45,
    'project_in_progress': 50,
    'project_dispatched': 60,
    'project_completed': 70,
    'rejected': 90,
    'lost': 90,
}

# Statuses that only come from a real downstream document (safe to backfill on existing leads).
DOWNSTREAM_STATUSES = {
    'enquiry_created',
    'quotation_generated',
    'quotation_sent',
    'quotation_rejected',
    'po_received',
    'order_confirmed',
    'won',
    'project_created',
    'project_in_design',
    'project_in_progress',
    'project_dispatched',
    'project_completed',
}


def _clean(val):
    return str(val or '').strip()


def _project_lifecycle(prj):
    st = _clean(prj.get('current_status')).lower()
    stage = _clean(prj.get('stage'))
    stage_l = stage.lower()
    try:
        pct = int(prj.get('progress_percent') or 0)
    except (TypeError, ValueError):
        pct = 0
    ref = _clean(prj.get('project_number')) or _clean(prj.get('id'))
    link = f"/projects/{ref}" if ref else '/projects'

    if st == 'completed' or pct >= 100 or stage_l == 'completed':
        return {
            'status': 'project_completed',
            'label': f'Project Completed ({max(pct, 100)}%)',
            'ref': ref,
            'link': link,
            'progress': max(pct, 100),
        }
    if 'dispatch' in st or 'dispatch' in stage_l or 'deliver' in stage_l:
        return {
            'status': 'project_dispatched',
            'label': f'Dispatched{f" ({pct}%)" if pct else ""}',
            'ref': ref,
            'link': link,
            'progress': pct,
        }
    if st in ('in_progress', 'production', 'qc', 'ready_for_dispatch') or pct >= 35:
        label_stage = stage if stage else 'In Production'
        return {
            'status': 'project_in_progress',
            'label': f'{label_stage}{f" ({pct}%)" if pct else ""}',
            'ref': ref,
            'link': link,
            'progress': pct,
        }
    if st == 'design':
        return {
            'status': 'project_in_design',
            'label': f'In Design{f" ({pct}%)" if pct else ""}',
            'ref': ref,
            'link': link,
            'progress': pct,
        }
    return {
        'status': 'project_created',
        'label': f'Project Created{f" · {stage}" if stage else ""}',
        'ref': ref,
        'link': link,
        'progress': pct,
    }


def _quotation_lifecycle(quo):
    qst = _clean(quo.get('status')).lower()
    ref = _clean(quo.get('quotation_number')) or _clean(quo.get('id'))
    qid = _clean(quo.get('id')) or ref
    link = f"/crm/quotations/{qid}" if qid else '/crm/quotations'
    revs = quo.get('revisions') or []
    has_sent_rev = isinstance(revs, list) and any(
        isinstance(r, dict) and _clean(r.get('status')).lower() == 'sent'
        for r in revs
    )
    if qst == 'accepted':
        return {'status': 'won', 'label': 'Quotation Accepted', 'ref': ref, 'link': link, 'progress': None}
    if qst == 'sent' or has_sent_rev:
        return {'status': 'quotation_sent', 'label': 'Quotation Sent', 'ref': ref, 'link': link, 'progress': None}
    if qst == 'rejected':
        return {'status': 'quotation_rejected', 'label': 'Quotation Rejected', 'ref': ref, 'link': link, 'progress': None}
    return {'status': 'quotation_generated', 'label': 'Quotation Generated', 'ref': ref, 'link': link, 'progress': None}


def build_lead_lifecycle_map(leads):
    """Return {lead_id: {status, label, ref, link, progress}} for a list of Lead instances.

    Uses batched queries with zero N+1 overhead.
    """
    from .models import Lead, Enquiry, Quotation, CustomerPO, SalesOrder
    from apps.projects.models import ProjectJobMaster

    leads = [l for l in leads if l and (_clean(l.id) or _clean(l.lead_no))]
    if not leads:
        return {}

    # Identify unique converted_customer_id owners across ALL active leads
    cust_to_leads = defaultdict(set)
    for lid, lno, cid in Lead.objects.exclude(converted_customer_id__isnull=True).exclude(converted_customer_id='').values_list('id', 'lead_no', 'converted_customer_id'):
        cust_to_leads[_clean(cid)].add(_clean(lid) or _clean(lno))
    unique_cust_owner = {cid: next(iter(lset)) for cid, lset in cust_to_leads.items() if len(lset) == 1}

    # Index keys per lead
    key_to_lead = {}
    lead_enq_keys = defaultdict(set)
    lead_cust_id = {}
    all_lead_keys = set()
    all_enq_keys = set()
    for l in leads:
        lid = _clean(l.id)
        lno = _clean(l.lead_no)
        if lid:
            key_to_lead[lid] = lid
            all_lead_keys.add(lid)
        if lno:
            key_to_lead[lno] = lid
            all_lead_keys.add(lno)
        if _clean(l.converted_enquiry_id):
            eid = _clean(l.converted_enquiry_id)
            lead_enq_keys[lid].add(eid)
            all_enq_keys.add(eid)
        if _clean(l.converted_customer_id):
            lead_cust_id[lid] = _clean(l.converted_customer_id)

    unique_target_custs = {cid for cid, owner in unique_cust_owner.items() if owner in key_to_lead.values()}

    # 1. Enquiries
    enq_by_lead = defaultdict(list)
    enq_key_to_lead = {}
    for lid, eids in lead_enq_keys.items():
        for eid in eids:
            enq_key_to_lead[eid] = lid

    enq_q = Q(lead_id__in=all_lead_keys)
    if all_enq_keys:
        enq_q |= Q(id__in=all_enq_keys) | Q(enquiry_no__in=all_enq_keys)
    enq_rows = list(
        Enquiry.objects.filter(enq_q)
        .values('id', 'enquiry_no', 'lead_id', 'status', 'created_at')
        .order_by('created_at', 'id')
    )
    for e in enq_rows:
        owner = key_to_lead.get(_clean(e['lead_id'])) or enq_key_to_lead.get(_clean(e['id'])) or enq_key_to_lead.get(_clean(e['enquiry_no']))
        if not owner:
            continue
        enq_by_lead[owner].append(e)
        if _clean(e['id']):
            enq_key_to_lead[_clean(e['id'])] = owner
            all_enq_keys.add(_clean(e['id']))
        if _clean(e['enquiry_no']):
            enq_key_to_lead[_clean(e['enquiry_no'])] = owner
            all_enq_keys.add(_clean(e['enquiry_no']))

    # 2. Quotations
    quo_by_lead = defaultdict(list)
    quo_key_to_lead = {}
    quo_q = Q(lead_id__in=all_lead_keys)
    if all_enq_keys:
        quo_q |= Q(enquiry_id__in=all_enq_keys)
    if unique_target_custs:
        quo_q |= Q(customer_id__in=unique_target_custs)
    quo_rows = list(
        Quotation.objects.filter(quo_q)
        .values('id', 'quotation_number', 'lead_id', 'enquiry_id', 'customer_id', 'status', 'revisions', 'created_at')
        .order_by('created_at', 'id')
    )
    for q in quo_rows:
        owner = (
            key_to_lead.get(_clean(q['lead_id']))
            or enq_key_to_lead.get(_clean(q['enquiry_id']))
            or unique_cust_owner.get(_clean(q['customer_id']))
        )
        if not owner or owner not in key_to_lead.values():
            continue
        quo_by_lead[owner].append(q)
        if _clean(q['id']):
            quo_key_to_lead[_clean(q['id'])] = owner
        if _clean(q['quotation_number']):
            quo_key_to_lead[_clean(q['quotation_number'])] = owner

    # 3. Customer POs
    po_by_lead = defaultdict(list)
    po_key_to_lead = {}
    po_q = Q()
    all_quo_keys = set(quo_key_to_lead.keys())
    if all_quo_keys:
        po_q |= Q(quotation_id__in=all_quo_keys) | Q(quotation_number__in=all_quo_keys)
    if unique_target_custs:
        po_q |= Q(customer_id__in=unique_target_custs)
    if po_q:
        po_rows = list(
            CustomerPO.objects.filter(po_q)
            .values('id', 'po_number', 'internal_cpo_no', 'quotation_id', 'quotation_number', 'customer_id', 'status', 'created_at')
            .order_by('created_at', 'id')
        )
        for po in po_rows:
            owner = (
                quo_key_to_lead.get(_clean(po['quotation_id']))
                or quo_key_to_lead.get(_clean(po['quotation_number']))
                or unique_cust_owner.get(_clean(po['customer_id']))
            )
            if not owner or owner not in key_to_lead.values():
                continue
            po_by_lead[owner].append(po)
            for k in (po['id'], po['internal_cpo_no'], po['po_number']):
                if _clean(k):
                    po_key_to_lead[_clean(k)] = owner

    # 4. Sales Orders
    so_by_lead = defaultdict(list)
    so_key_to_lead = {}
    so_q = Q()
    all_po_keys = set(po_key_to_lead.keys())
    if all_po_keys:
        so_q |= Q(customer_po_id__in=all_po_keys) | Q(customer_po_number__in=all_po_keys)
    if all_quo_keys:
        so_q |= Q(quotation_id__in=all_quo_keys) | Q(quotation_number__in=all_quo_keys)
    if unique_target_custs:
        so_q |= Q(customer_id__in=unique_target_custs)
    if so_q:
        so_rows = list(
            SalesOrder.objects.filter(so_q)
            .values('id', 'sales_order_number', 'customer_po_id', 'customer_po_number', 'quotation_id', 'quotation_number', 'customer_id', 'status', 'project_id', 'created_at')
            .order_by('created_at', 'id')
        )
        for so in so_rows:
            owner = (
                po_key_to_lead.get(_clean(so['customer_po_id']))
                or po_key_to_lead.get(_clean(so['customer_po_number']))
                or quo_key_to_lead.get(_clean(so['quotation_id']))
                or quo_key_to_lead.get(_clean(so['quotation_number']))
                or unique_cust_owner.get(_clean(so['customer_id']))
            )
            if not owner or owner not in key_to_lead.values():
                continue
            so_by_lead[owner].append(so)
            for k in (so['id'], so['sales_order_number']):
                if _clean(k):
                    so_key_to_lead[_clean(k)] = owner

    # 5. Projects
    prj_by_lead = defaultdict(list)
    all_so_keys = set(so_key_to_lead.keys())
    prj_ids_from_so = {
        _clean(so['project_id'])
        for so_list in so_by_lead.values()
        for so in so_list
        if _clean(so.get('project_id'))
    }
    so_prj_to_lead = {
        _clean(so['project_id']): owner
        for owner, so_list in so_by_lead.items()
        for so in so_list
        if _clean(so.get('project_id'))
    }
    prj_q = Q()
    if all_so_keys:
        prj_q |= Q(sales_order_id__in=all_so_keys) | Q(sales_order_number__in=all_so_keys)
    if all_po_keys:
        prj_q |= Q(customer_po_number__in=all_po_keys)
    if prj_ids_from_so:
        prj_q |= Q(id__in=prj_ids_from_so) | Q(project_number__in=prj_ids_from_so)
    if unique_target_custs:
        prj_q |= Q(customer_id__in=unique_target_custs)
    if prj_q:
        prj_rows = list(
            ProjectJobMaster.objects.filter(prj_q)
            .values('id', 'project_number', 'sales_order_id', 'sales_order_number', 'customer_po_number', 'customer_id', 'current_status', 'stage', 'progress_percent', 'created_at')
            .order_by('created_at', 'id')
        )
        for p in prj_rows:
            owner = (
                so_prj_to_lead.get(_clean(p['id']))
                or so_prj_to_lead.get(_clean(p['project_number']))
                or so_key_to_lead.get(_clean(p['sales_order_id']))
                or so_key_to_lead.get(_clean(p['sales_order_number']))
                or po_key_to_lead.get(_clean(p['customer_po_number']))
                or unique_cust_owner.get(_clean(p['customer_id']))
            )
            if not owner or owner not in key_to_lead.values():
                continue
            prj_by_lead[owner].append(p)

    # Assemble furthest reached milestone per lead
    result = {}
    for l in leads:
        lid = _clean(l.id)
        if not lid:
            continue
        if prj_by_lead.get(lid):
            best = max(
                (_project_lifecycle(p) for p in prj_by_lead[lid]),
                key=lambda x: (STAGE_RANK.get(x['status'], 0), x.get('progress') or 0),
            )
            result[lid] = best
        elif so_by_lead.get(lid):
            so = so_by_lead[lid][-1]
            ref = _clean(so.get('sales_order_number')) or _clean(so.get('id'))
            result[lid] = {
                'status': 'order_confirmed',
                'label': 'Order Confirmed',
                'ref': ref,
                'link': '/crm/sales-orders',
                'progress': None,
            }
        elif po_by_lead.get(lid):
            po = po_by_lead[lid][-1]
            ref = _clean(po.get('po_number')) or _clean(po.get('internal_cpo_no')) or _clean(po.get('id'))
            result[lid] = {
                'status': 'po_received',
                'label': 'PO Received',
                'ref': ref,
                'link': '/crm/customer-pos',
                'progress': None,
            }
        elif quo_by_lead.get(lid):
            best = max(
                (_quotation_lifecycle(q) for q in quo_by_lead[lid]),
                key=lambda x: STAGE_RANK.get(x['status'], 0),
            )
            result[lid] = best
        elif enq_by_lead.get(lid):
            enq = enq_by_lead[lid][-1]
            ref = _clean(enq.get('enquiry_no')) or _clean(enq.get('id'))
            eid = _clean(enq.get('id')) or ref
            result[lid] = {
                'status': 'enquiry_created',
                'label': 'Enquiry Created',
                'ref': ref,
                'link': f'/crm/enquiries/new?id={eid}',
                'progress': None,
            }
    return result


def sync_leads(leads, allow_override_terminal=False):
    """Persist computed downstream lifecycle status onto Lead.status where downstream docs exist."""
    from .models import Lead
    leads = [l for l in leads if l]
    if not leads:
        return 0
    lmap = build_lead_lifecycle_map(leads)
    changed = 0
    for lead in leads:
        info = lmap.get(_clean(lead.id))
        if not info:
            continue
        new_status = info['status']
        old_status = _clean(lead.status).lower()
        if not allow_override_terminal and old_status in ('rejected', 'lost'):
            continue
        if old_status != new_status:
            Lead.objects.filter(id=lead.id).update(status=new_status)
            changed += 1
    return changed


def sync_lead_ids(lead_ids, allow_override_terminal=False):
    from .models import Lead
    clean_ids = [x for x in {_clean(i) for i in lead_ids} if x]
    if not clean_ids:
        return 0
    leads = list(Lead.objects.filter(Q(id__in=clean_ids) | Q(lead_no__in=clean_ids)))
    return sync_leads(leads, allow_override_terminal=allow_override_terminal)


def sync_all_lead_statuses():
    from .models import Lead
    leads = list(Lead.objects.all())
    return sync_leads(leads, allow_override_terminal=False)


def _leads_for_customer_if_unique(customer_id):
    from .models import Lead
    cid = _clean(customer_id)
    if not cid:
        return []
    qs = list(Lead.objects.filter(converted_customer_id=cid))
    return qs if len(qs) == 1 else []


def _sync_for_enquiry(enq, created=False):
    from .models import Lead
    lead_id = _clean(enq.lead_id)
    if lead_id:
        if created:
            Lead.objects.filter(Q(id=lead_id) | Q(lead_no=lead_id)).filter(
                Q(converted_enquiry_id__isnull=True) | Q(converted_enquiry_id='')
            ).update(converted_enquiry_id=enq.id)
        sync_lead_ids([lead_id], allow_override_terminal=created)


def _sync_for_quotation(quo, created=False):
    from .models import Enquiry
    lead_ids = []
    if _clean(quo.lead_id):
        lead_ids.append(quo.lead_id)
    if _clean(quo.enquiry_id):
        enq = Enquiry.objects.filter(Q(id=quo.enquiry_id) | Q(enquiry_no=quo.enquiry_id)).first()
        if enq and _clean(enq.lead_id):
            lead_ids.append(enq.lead_id)
    if not lead_ids:
        lead_ids.extend(l.id for l in _leads_for_customer_if_unique(quo.customer_id))
    if lead_ids:
        sync_lead_ids(lead_ids, allow_override_terminal=created)


def _sync_for_customer_po(po, created=False):
    from .models import Quotation
    lead_ids = []
    qref = _clean(po.quotation_id) or _clean(po.quotation_number)
    if qref:
        q = Quotation.objects.filter(Q(id=qref) | Q(quotation_number=qref)).first()
        if q:
            return _sync_for_quotation(q, created=created)
    lead_ids.extend(l.id for l in _leads_for_customer_if_unique(po.customer_id))
    if lead_ids:
        sync_lead_ids(lead_ids, allow_override_terminal=created)


def _sync_for_sales_order(so, created=False):
    from .models import CustomerPO, Quotation
    pref = _clean(so.customer_po_id) or _clean(so.customer_po_number)
    if pref:
        po = CustomerPO.objects.filter(Q(id=pref) | Q(internal_cpo_no=pref) | Q(po_number=pref)).first()
        if po:
            return _sync_for_customer_po(po, created=created)
    qref = _clean(so.quotation_id) or _clean(so.quotation_number)
    if qref:
        q = Quotation.objects.filter(Q(id=qref) | Q(quotation_number=qref)).first()
        if q:
            return _sync_for_quotation(q, created=created)
    lead_ids = [l.id for l in _leads_for_customer_if_unique(so.customer_id)]
    if lead_ids:
        sync_lead_ids(lead_ids, allow_override_terminal=created)


def _sync_for_project(prj, created=False):
    from .models import SalesOrder, CustomerPO
    so_ref = _clean(prj.sales_order_id) or _clean(prj.sales_order_number)
    if so_ref:
        so = SalesOrder.objects.filter(Q(id=so_ref) | Q(sales_order_number=so_ref)).first()
        if so:
            return _sync_for_sales_order(so, created=created)
    po_ref = _clean(prj.customer_po_number)
    if po_ref:
        po = CustomerPO.objects.filter(Q(id=po_ref) | Q(internal_cpo_no=po_ref) | Q(po_number=po_ref)).first()
        if po:
            return _sync_for_customer_po(po, created=created)
    lead_ids = [l.id for l in _leads_for_customer_if_unique(prj.customer_id)]
    if lead_ids:
        sync_lead_ids(lead_ids, allow_override_terminal=created)


def _safe(fn):
    def handler(sender, instance, created=False, **kwargs):
        try:
            fn(instance, created=created)
        except Exception:
            log.exception('lead status sync failed for %s', sender)
    return handler


def connect():
    from .models import Enquiry, Quotation, CustomerPO, SalesOrder
    from apps.projects.models import ProjectJobMaster

    post_save.connect(_safe(_sync_for_enquiry), sender=Enquiry, weak=False, dispatch_uid='lead_sync_enquiry')
    post_save.connect(_safe(_sync_for_quotation), sender=Quotation, weak=False, dispatch_uid='lead_sync_quotation')
    post_save.connect(_safe(_sync_for_customer_po), sender=CustomerPO, weak=False, dispatch_uid='lead_sync_cpo')
    post_save.connect(_safe(_sync_for_sales_order), sender=SalesOrder, weak=False, dispatch_uid='lead_sync_so')
    post_save.connect(_safe(_sync_for_project), sender=ProjectJobMaster, weak=False, dispatch_uid='lead_sync_project')
