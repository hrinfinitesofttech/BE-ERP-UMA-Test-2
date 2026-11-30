"""
Project progress follows the work automatically, also after production:
  design released 35% -> material issued 50% (existing) -> finished goods QC passed 80% -> dispatched 90%
  -> delivered 95% -> sales invoice approved 100% (project completed).
Progress only ever moves forward.
"""
import logging

from django.db.models.signals import post_save

log = logging.getLogger(__name__)


def _advance(job_ref, pct, stage, project_ref=''):
    from .models import ProjectJobMaster
    prj = None
    for ref in (project_ref, job_ref):
        if ref:
            prj = (ProjectJobMaster.objects.filter(id=ref).first() or ProjectJobMaster.objects.filter(job_number=ref).first()
                   or ProjectJobMaster.objects.filter(project_number=ref).first())
        if prj:
            break
    if not prj or (prj.progress_percent or 0) >= pct:
        return
    prj.progress_percent = pct
    prj.stage = stage[:50]
    prj.current_status = 'completed' if pct >= 100 else 'in_progress'
    prj.save(update_fields=['progress_percent', 'stage', 'current_status'])


def _safe(fn):
    def handler(sender, instance, **kwargs):
        try:
            fn(instance)
        except Exception:
            log.exception('project progress update failed')
    return handler


def _fg(fg):
    if 'pass' in (fg.qc_status or '').lower():
        _advance(fg.job_number or fg.job_id, 80, 'Finished Goods - QC Cleared')


def _dispatch(d):
    s = (d.status or '').lower()
    if 'deliver' in s:
        _advance(d.job_number or d.job_id, 95, 'Delivered to Customer')
    elif 'dispatch' in s or 'transit' in s:
        _advance(d.job_number or d.job_id, 90, 'Dispatched')


def _invoice(inv):
    if (inv.status or '').lower() in ('approved', 'posted', 'paid', 'sent'):
        _advance(inv.job_number, 100, 'Invoiced & Closed', inv.project_id)


def connect():
    from apps.production.models import DispatchOrder, FinishedGoodsItem
    from apps.accounting.models import SalesInvoice
    post_save.connect(_safe(_fg), sender=FinishedGoodsItem, weak=False, dispatch_uid='prj_progress_fg')
    post_save.connect(_safe(_dispatch), sender=DispatchOrder, weak=False, dispatch_uid='prj_progress_dispatch')
    post_save.connect(_safe(_invoice), sender=SalesInvoice, weak=False, dispatch_uid='prj_progress_invoice')
