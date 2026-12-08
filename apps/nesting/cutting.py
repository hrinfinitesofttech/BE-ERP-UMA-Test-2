"""API of the Nesting & Cutting module, under /api/nesting/cutting/."""
from collections import defaultdict
from datetime import date, datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounting.models import SalesInvoice
from apps.authentication.models import User
from apps.core.rbac_permissions import is_admin
from apps.store import stock

from .cutting_models import (
    DENSITY_KG_M3, CuttingEntry, CuttingFile, CuttingJob, CuttingLog, CuttingPart, CuttingSettings, CuttingSheet,
    Dispatch, MaterialIssue, MaterialRequest, NestingScrap, SheetMovement, sheet_weight,
)
from .models import CuttingPermission

LIVE = ('approved', 'cutting', 'hold', 'cut')          # approved by the admin: material may move
SPEC_FIELDS = ('part_name', 'drawing_number', 'material_type', 'grade', 'thickness_mm', 'length_mm', 'width_mm', 'required_qty')
MAX_FILE_CHARS = 2_100_000                              # about 1.5 MB
WEIGHT_TOLERANCE = 1.01                                 # actual weighing may differ by 1%


class Refused(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def name_of(user):
    return user.get_full_name() or user.get_username()


def can_approve(user):
    return is_admin(user) or user.id in CuttingSettings.load().approver_ids


def notify(department, title, message, link, kind='info', priority='normal'):
    from .views import notify as send
    send(department, title, message, link, kind, priority)


def log(job, action, user, remarks=''):
    CuttingLog.objects.create(job=job, action=action, by=name_of(user), remarks=str(remarks or ''))


# ------------------------------------------------------------------------------------------------ input

def text(data, key, limit=200, default=''):
    return str(data.get(key) if data.get(key) is not None else default).strip()[:limit]


def num(data, key, label=None, minimum=0, required=False):
    value = data.get(key)
    label = label or key.replace('_', ' ')
    if value in (None, ''):
        if required:
            raise Refused(f'Enter {label}.')
        return 0.0
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise Refused(f'{label.capitalize()} must be a number.')
    if value != value or value in (float('inf'), float('-inf')) or value < minimum:
        raise Refused(f'{label.capitalize()} cannot be less than {minimum:g}.')
    return value


def whole(data, key, label=None, minimum=0, required=False):
    value = num(data, key, label, minimum, required)
    if value != int(value):
        raise Refused(f"{(label or key.replace('_', ' ')).capitalize()} must be a whole number.")
    return int(value)


def day(data, key, default=None):
    value = data.get(key)
    if not value:
        return default
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        raise Refused(f'Wrong date: {value}')


# ------------------------------------------------------------------------------------------------ output

def part_figures(job):
    """{part_id: good, rejected, handed over, on the way} from entries and dispatches."""
    figures = defaultdict(lambda: {'good': 0, 'rejected': 0, 'received': 0, 'in_transit': 0})
    for entry in job.entries.all():
        figures[entry.part_id]['good'] += entry.good_qty
        figures[entry.part_id]['rejected'] += entry.rejected_qty
    for dispatch in job.dispatches.all():
        for line in dispatch.lines:
            if dispatch.status == 'received':
                figures[line['part_id']]['received'] += line.get('received', line['qty'])
            else:
                figures[line['part_id']]['in_transit'] += line['qty']
    return figures


def part_row(part, f):
    return {
        'id': part.id, **{key: getattr(part, key) for key in SPEC_FIELDS}, 'rate': part.rate,
        'unit_weight_kg': part.unit_weight_kg,
        'good_qty': f['good'], 'rejected_qty': f['rejected'], 'pending_qty': max(0, part.required_qty - f['good']),
        'received_qty': f['received'], 'in_transit_qty': f['in_transit'],
        'ready_qty': max(0, f['good'] - f['received'] - f['in_transit']),
    }


def sheet_row(sheet):
    return {
        'id': sheet.id, 'sheet_no': sheet.sheet_no, 'kind': sheet.kind, 'material_name': sheet.material_name,
        'material_type': sheet.material_type, 'grade': sheet.grade, 'thickness_mm': sheet.thickness_mm,
        'length_mm': sheet.length_mm, 'width_mm': sheet.width_mm, 'area_m2': sheet.area_m2,
        'unit_weight_kg': sheet.unit_weight_kg, 'weight_is_actual': sheet.weight_is_actual, 'quantity': sheet.quantity,
        'total_weight_kg': round(sheet.unit_weight_kg * sheet.quantity, 3),
        'total_area_m2': round(sheet.area_m2 * sheet.quantity, 3),
        'uom': sheet.uom, 'ownership': sheet.ownership, 'customer_name': sheet.customer_name, 'job_id': sheet.job_id,
        'job_number': sheet.job.number if sheet.job_id else '', 'location': sheet.location, 'rate_per_kg': sheet.rate_per_kg,
        'item_code': sheet.item_code, 'parent_no': sheet.parent.sheet_no if sheet.parent_id else '',
        'status': 'Available' if sheet.quantity > 0 else 'Used up',
        'files': [{'id': f.id, 'name': f.name} for f in sheet.files.all()],
    }


def issue_row(issue):
    sheet = issue.sheet
    return {
        'id': issue.id, 'number': issue.number, 'job_id': issue.job_id, 'job_number': issue.job.number,
        'party': issue.job.party, 'sheet_id': sheet.id, 'sheet_no': sheet.sheet_no, 'material_type': sheet.material_type,
        'grade': sheet.grade, 'thickness_mm': sheet.thickness_mm, 'length_mm': sheet.length_mm, 'width_mm': sheet.width_mm,
        'unit_weight_kg': sheet.unit_weight_kg, 'ownership': sheet.ownership,
        'quantity': issue.quantity, 'weight_kg': issue.weight_kg, 'returned_qty': issue.returned_qty,
        'returned_kg': round(issue.returned_kg, 3), 'scrap_kg': round(issue.scrap_kg, 3), 'loss_kg': round(issue.loss_kg, 3),
        'balance_kg': issue.balance_kg, 'cutting_kg': issue.balance_kg if issue.settled else 0,
        'net_consumption_kg': round(issue.weight_kg - issue.returned_kg, 3) if issue.settled else 0,
        'settled': issue.settled, 'date': issue.date, 'issued_by': issue.issued_by,
    }


def dispatch_row(dispatch, parts=None):
    parts = parts if parts is not None else {p.id: p for p in dispatch.job.parts.all()}
    lines = [{**line, 'part_name': parts[line['part_id']].part_name, 'drawing_number': parts[line['part_id']].drawing_number}
             for line in dispatch.lines if line['part_id'] in parts]
    invoice = SalesInvoice.objects.filter(id=dispatch.invoice_id).first() if dispatch.invoice_id else None
    return {
        'id': dispatch.id, 'number': dispatch.number, 'job_id': dispatch.job_id, 'job_number': dispatch.job.number,
        'party': dispatch.job.party, 'kind': dispatch.kind, 'date': dispatch.date, 'lines': lines,
        'material_returned': dispatch.material_returned, 'status': dispatch.status, 'vehicle_no': dispatch.vehicle_no,
        'remarks': dispatch.remarks, 'issued_by': dispatch.issued_by, 'received_by': dispatch.received_by,
        'received_at': dispatch.received_at,
        'invoice': None if not invoice else {
            'id': invoice.id, 'number': invoice.invoice_number, 'amount': float(invoice.grand_total),
            'paid': float(invoice.paid_amount), 'status': invoice.status, 'payment_status': invoice.payment_status},
    }


def job_row(job, detail=False):
    figures = part_figures(job)
    parts = [part_row(p, figures[p.id]) for p in job.parts.all()]
    required = sum(p['required_qty'] for p in parts)
    good = sum(min(p['good_qty'], p['required_qty']) for p in parts)
    issues = list(job.issues.all())
    row = {
        key: getattr(job, key) for key in (
            'id', 'number', 'order_number', 'job_type', 'status', 'priority', 'project_id', 'project_number', 'project_name',
            'job_order_no', 'customer_id', 'customer_name', 'company_name', 'contact', 'email', 'address', 'gstin',
            'material_ownership', 'rate_unit', 'lumpsum', 'gst_percent', 'expected_date', 'remarks', 'layout_reference',
            'layout_notes', 'planned_sheets', 'utilisation_percent', 'machine', 'operator', 'created_by', 'created_at',
            'closed_at')
    }
    row.update({
        'party': job.party, 'parts': parts, 'required_qty': required, 'good_qty': good, 'pending_qty': required - good,
        'rejected_qty': sum(p['rejected_qty'] for p in parts), 'ready_qty': sum(p['ready_qty'] for p in parts),
        'received_qty': sum(p['received_qty'] for p in parts), 'in_transit_qty': sum(p['in_transit_qty'] for p in parts),
        'progress': round(good * 100 / required) if required else 0,
        'issued_kg': round(sum(i.weight_kg for i in issues), 3),
        'returned_kg': round(sum(i.returned_kg for i in issues), 3),
        'scrap_kg': round(sum(i.scrap_kg for i in issues), 3),
        'open_issues': sum(not i.settled for i in issues),
    })
    if detail:
        by_id = {p.id: p for p in job.parts.all()}
        row.update({
            'issues': [issue_row(i) for i in issues],
            'entries': [{
                'id': e.id, 'date': e.date, 'part_id': e.part_id, 'part_name': by_id[e.part_id].part_name,
                'good_qty': e.good_qty, 'rejected_qty': e.rejected_qty, 'machine': e.machine, 'operator': e.operator,
                'material_used': e.material_used, 'remarks': e.remarks, 'by': e.by} for e in job.entries.all()],
            'dispatches': [dispatch_row(d, by_id) for d in job.dispatches.all()],
            'customer_sheets': [sheet_row(s) for s in job.customer_sheets.all()],
            'logs': [{'action': entry.action, 'remarks': entry.remarks, 'by': entry.by, 'at': entry.at} for entry in job.logs.all()],
            'files': [{'id': f.id, 'name': f.name, 'by': f.by} for f in job.files.all()],
        })
    return row


def jobs_queryset():
    return CuttingJob.objects.prefetch_related('parts', 'entries', 'dispatches', 'issues__sheet')


# ------------------------------------------------------------------------------------------------ job entry

def _header(job, data):
    for key, limit in (('priority', 10), ('project_id', 64), ('project_number', 64), ('project_name', 255), ('job_order_no', 64),
                       ('customer_id', 64), ('customer_name', 200), ('company_name', 200), ('contact', 60), ('email', 120),
                       ('address', 2000), ('gstin', 20), ('remarks', 4000)):
        if key in data:
            setattr(job, key, text(data, key, limit))
    if 'expected_date' in data:
        job.expected_date = day(data, 'expected_date')
    if job.job_type == 'external':
        if 'material_ownership' in data:
            job.material_ownership = 'customer' if data.get('material_ownership') == 'customer' else 'company'
        if data.get('rate_unit') in ('pcs', 'kg', 'job'):
            job.rate_unit = data['rate_unit']
        if 'lumpsum' in data:
            job.lumpsum = num(data, 'lumpsum', 'job rate')
        if 'gst_percent' in data:
            job.gst_percent = num(data, 'gst_percent', 'GST %')
        if not (job.customer_name or job.company_name):
            raise Refused('Enter the customer or company name.')
    elif not (job.project_id or job.project_number or job.project_name):
        raise Refused('Select the project.')


def _part_values(data, line):
    if not text(data, 'part_name'):
        raise Refused(f'Line {line}: enter the part name.')
    material = text(data, 'material_type', 30, 'MS') or 'MS'
    values = {
        'part_name': text(data, 'part_name'), 'drawing_number': text(data, 'drawing_number', 100),
        'material_type': material, 'grade': text(data, 'grade', 60),
        'thickness_mm': num(data, 'thickness_mm', f'line {line} thickness', required=True),
        'length_mm': num(data, 'length_mm', f'line {line} length'), 'width_mm': num(data, 'width_mm', f'line {line} width'),
        'required_qty': whole(data, 'required_qty', f'line {line} quantity', minimum=1, required=True),
        'rate': num(data, 'rate', f'line {line} rate'),
    }
    if values['thickness_mm'] <= 0:
        raise Refused(f'Line {line}: enter the sheet thickness.')
    return values


def _save_parts(job, parts):
    """Replace the part list. Returns True when a drawing / material / quantity actually changed."""
    if not isinstance(parts, list) or not parts:
        raise Refused('Add at least one part to cut.')
    existing = {p.id: p for p in job.parts.all()}
    figures = part_figures(job) if job.pk else {}
    changed, keep = False, set()
    for line, data in enumerate(parts, 1):
        values = _part_values(data, line)
        part = existing.get(data.get('id'))
        if part:
            keep.add(part.id)
            if any(getattr(part, k) != values[k] for k in SPEC_FIELDS):
                changed = True
                cut = figures.get(part.id, {}).get('good', 0)
                if values['required_qty'] < cut:
                    raise Refused(f"{part.part_name}: {cut} are already cut, the quantity cannot be less.")
            for key, value in values.items():
                setattr(part, key, value)
            part.save()
        else:
            changed = True
            keep.add(CuttingPart.objects.create(job=job, **values).id)
    for part_id, part in existing.items():
        if part_id not in keep:
            if part.entries.exists():
                raise Refused(f'{part.part_name} already has cutting entries and cannot be removed.')
            part.delete()
            changed = True
    return changed


def create_job(data, user):
    job_type = data.get('job_type')
    if job_type not in ('internal', 'external'):
        raise Refused('Choose internal project or external job work.')
    job = CuttingJob(job_type=job_type, created_by=name_of(user))
    _header(job, data)
    job.save()
    _save_parts(job, data.get('parts'))
    log(job, 'created', user)
    if job_type == 'internal':
        notify('nesting', 'New cutting request', f'{job.number} for {job.party}.', f'/nesting/cutting/job/{job.id}')
    return job


def edit_job(job, data, user):
    if job.status in ('closed', 'cancelled'):
        raise Refused('A closed or cancelled job cannot be changed.')
    ownership = job.material_ownership
    _header(job, data)
    changed = _save_parts(job, data['parts']) if 'parts' in data else False
    if ownership != job.material_ownership:
        if job.issues.exists() or job.customer_sheets.exists():
            raise Refused('Material has already moved for this job, so its ownership cannot change.')
        changed = True
    if changed and job.status in LIVE:
        job.status = 'pending'
        log(job, 'changed', user, 'Drawing / material / quantity changed - approval needed again')
        notify('management', 'Cutting job changed', f'{job.number} was changed and needs approval again.',
               '/nesting/cutting/approvals', 'approval_request', 'high')
    else:
        log(job, 'edited', user)
    job.save()


def _status_from_progress(job):
    figures = part_figures(job)
    if all(figures[p.id]['good'] >= p.required_qty for p in job.parts.all()):
        return 'cut'
    return 'hold' if job.entries.exists() else 'approved'


# ------------------------------------------------------------------------------------------------ job actions

def submit(job, data, user):
    if job.status not in ('draft', 'revision', 'rejected'):
        raise Refused('This job is not waiting to be submitted.')
    job.status = 'pending'
    job.save()
    log(job, 'submitted', user, data.get('remarks'))
    notify('management', 'Cutting approval needed', f'{job.number} - {job.party} is waiting for approval.',
           '/nesting/cutting/approvals', 'approval_request', 'high')


def _decide(job, user, status, action, remarks, need_remarks=False):
    if not can_approve(user):
        raise Refused('Only the admin / approver can decide cutting jobs.', 403)
    if job.status != 'pending':
        raise Refused('This job is not waiting for approval.')
    if need_remarks and not str(remarks or '').strip():
        raise Refused('Write the reason in the remarks.')
    job.status = status
    if status == 'approved':
        job.order_number = job.order_number or f"CJO-{job.number.split('-', 2)[-1]}-{job.job_type[:3].upper()}"
        job.status = _status_from_progress(job)
    job.save()
    log(job, action, user, remarks)
    notify('nesting', f'Cutting job {action}', f'{job.number} was {action} by {name_of(user)}. {remarks or ""}'.strip(),
           f'/nesting/cutting/job/{job.id}', 'success' if action == 'approved' else 'warning', 'high')


def approve(job, data, user):
    _decide(job, user, 'approved', 'approved', data.get('remarks'))


def reject(job, data, user):
    _decide(job, user, 'rejected', 'rejected', data.get('remarks'), True)


def revision(job, data, user):
    _decide(job, user, 'revision', 'revision', data.get('remarks'), True)


def plan(job, data, user):
    if job.status in ('closed', 'cancelled'):
        raise Refused('This job is closed.')
    job.layout_reference = text(data, 'layout_reference', 150)
    job.layout_notes = text(data, 'layout_notes', 4000)
    job.planned_sheets = whole(data, 'planned_sheets')
    job.utilisation_percent = min(100.0, num(data, 'utilisation_percent', 'utilisation'))
    job.machine = text(data, 'machine', 150)
    job.operator = text(data, 'operator', 150)
    job.save()
    log(job, 'planned', user, job.layout_reference)


def start(job, data, user):
    if job.status not in ('approved', 'hold'):
        raise Refused('Cutting can start only on an approved job.')
    machine = text(data, 'machine', 150) or job.machine
    if not machine:
        raise Refused('Choose the cutting machine.')
    if not job.issues.exists():
        raise Refused('Issue the sheets from the Nesting Store before cutting starts.')
    # one job per machine: the next one starts after this one is finished or put on hold
    busy = CuttingJob.objects.filter(status='cutting', machine__iexact=machine).exclude(pk=job.pk).first()
    old = CuttingPermission.objects.filter(status='approved', machine__iexact=machine).select_related('job').first()
    if busy or old:
        raise Refused(f'{machine} is still cutting {busy.number if busy else old.job.nesting_number}. '
                      'Finish that work (or put it on hold) first.')
    job.machine, job.operator = machine, text(data, 'operator', 150) or job.operator
    job.status = 'cutting'
    job.save()
    log(job, 'started', user, machine)


def hold(job, data, user):
    if job.status != 'cutting':
        raise Refused('Only a running job can be put on hold.')
    job.status = 'hold'
    job.save()
    log(job, 'hold', user, data.get('remarks'))


def entry(job, data, user):
    if job.status != 'cutting':
        raise Refused('Start cutting first. Entries are allowed only while the job is cutting.')
    part = job.parts.filter(id=data.get('part_id') or 0).first()
    if not part:
        raise Refused('Choose the part.')
    good, rejected = whole(data, 'good_qty', 'good quantity'), whole(data, 'rejected_qty', 'rejected quantity')
    if good + rejected <= 0:
        raise Refused('Enter the good or rejected quantity.')
    done = part_figures(job)[part.id]['good']
    if done + good > part.required_qty:
        raise Refused(f'{part.part_name}: only {part.required_qty - done} are pending. Cutting more than approved is not allowed.')
    when = day(data, 'date', timezone.localdate())
    if when > timezone.localdate():
        raise Refused('The cutting date cannot be in the future.')
    CuttingEntry.objects.create(
        job=job, part=part, date=when, good_qty=good, rejected_qty=rejected, machine=text(data, 'machine', 150) or job.machine,
        operator=text(data, 'operator', 150) or job.operator, material_used=text(data, 'material_used'),
        remarks=text(data, 'remarks', 255), by=name_of(user))
    log(job, 'cutting', user, f'{part.part_name}: {good} good, {rejected} rejected')
    fresh = jobs_queryset().get(pk=job.pk)
    figures = part_figures(fresh)
    if all(figures[p.id]['good'] >= p.required_qty for p in fresh.parts.all()):
        job.status = 'cut'
        job.save()
        log(job, 'completed', user, 'All parts are cut')
    if job.job_type == 'internal':
        notify('production', 'Cutting progress',
               f'{job.party}: {part.part_name} {done + good}/{part.required_qty} cut.', '/production/cutting')


def issue(job, data, user):
    if job.status not in ('approved', 'cutting', 'hold'):
        raise Refused('Material can be issued only for an approved job that is not finished.')
    sheet = CuttingSheet.objects.select_for_update().filter(id=data.get('sheet_id') or 0).first()
    if not sheet:
        raise Refused('Choose the sheet from the Nesting Store.')
    if job.material_ownership == 'customer':
        if sheet.job_id != job.id:
            raise Refused('This job uses the customer\'s own material. Receive it first and issue that sheet.')
    elif sheet.ownership != 'company':
        raise Refused('Customer-owned sheets can be used only for that customer\'s job.')
    quantity = whole(data, 'quantity', 'number of sheets', minimum=1, required=True)
    if quantity > sheet.quantity:
        raise Refused(f'{sheet.sheet_no}: only {sheet.quantity} in the Nesting Store.')
    weight = round(sheet.unit_weight_kg * quantity, 3)
    sheet.quantity -= quantity
    sheet.save()
    record = MaterialIssue.objects.create(job=job, sheet=sheet, quantity=quantity, weight_kg=weight,
                                          date=day(data, 'date', timezone.localdate()), issued_by=name_of(user))
    SheetMovement.objects.create(sheet=sheet, job=job, kind='issue', quantity=-quantity, weight_kg=-weight,
                                 by=name_of(user), remarks=record.number)
    log(job, 'issue', user, f'{record.number}: {quantity} x {sheet.sheet_no} ({weight:g} kg)')


def request_material(job, data, user):
    if job.status not in ('approved', 'cutting', 'hold'):
        raise Refused('Ask for material after the job is approved.')
    thickness = num(data, 'thickness_mm', 'thickness', required=True)
    record = MaterialRequest.objects.create(
        job=job, from_store='Production Store' if data.get('from_store') == 'Production Store' else 'Main Store',
        material_type=text(data, 'material_type', 30, 'MS') or 'MS', thickness_mm=thickness, size=text(data, 'size', 60),
        quantity=whole(data, 'quantity', 'number of sheets', minimum=1, required=True), remarks=text(data, 'remarks', 255),
        requested_by=name_of(user))
    log(job, 'material_request', user, f'{record.number}: {record.quantity} x {record.material_type} {thickness:g} mm from {record.from_store}')
    notify('store', 'Sheets needed by Nesting', f'{record.number} for {job.number}: {record.quantity} x '
           f'{record.material_type} {thickness:g} mm {record.size}.', '/nesting/cutting/store', 'info', 'high')


def request_row(r):
    return {'id': r.id, 'number': r.number, 'job_id': r.job_id, 'job_number': r.job.number, 'party': r.job.party,
            'from_store': r.from_store, 'material_type': r.material_type, 'thickness_mm': r.thickness_mm, 'size': r.size,
            'quantity': r.quantity, 'remarks': r.remarks, 'status': r.status, 'requested_by': r.requested_by,
            'requested_at': r.requested_at, 'closed_by': r.closed_by, 'sheet_no': r.sheet.sheet_no if r.sheet_id else ''}


def return_material(issue_record, data, user):
    """Untouched sheets, reusable remnants, scrap and process loss against one issue."""
    if issue_record.settled:
        raise Refused('Material of this issue is already reconciled.')
    job, sheet = issue_record.job, issue_record.sheet
    untouched = whole(data, 'untouched_qty', 'untouched sheets')
    if untouched > issue_record.quantity - issue_record.returned_qty:
        raise Refused('More untouched sheets than were issued.')
    remnants = []
    for line, row in enumerate(data.get('remnants') or [], 1):
        length, width = num(row, 'length_mm', f'remnant {line} length'), num(row, 'width_mm', f'remnant {line} width')
        area = num(row, 'area_m2', f'remnant {line} area') or round(length * width / 1_000_000, 4)
        actual = num(row, 'weight_kg', f'remnant {line} weight')
        weight = actual or sheet_weight(sheet.material_type, sheet.thickness_mm, area)
        if weight <= 0:
            raise Refused(f'Remnant {line}: enter its size, usable area or measured weight.')
        remnants.append((row, length, width, area, weight, bool(actual)))
    scrap, loss = num(data, 'scrap_kg', 'scrap weight'), num(data, 'loss_kg', 'process loss')
    back = untouched * sheet.unit_weight_kg + sum(r[4] for r in remnants)
    total = back + scrap + loss
    if total > issue_record.balance_kg * WEIGHT_TOLERANCE + 0.001:
        raise Refused(f'Return + scrap + loss is {total:g} kg but only {issue_record.balance_kg:g} kg of this issue is left.')
    who = name_of(user)
    if untouched:
        locked = CuttingSheet.objects.select_for_update().get(pk=sheet.pk)
        locked.quantity += untouched
        locked.save()
        SheetMovement.objects.create(sheet=locked, job=job, kind='return', quantity=untouched,
                                     weight_kg=round(untouched * sheet.unit_weight_kg, 3), by=who, remarks=issue_record.number)
    for row, length, width, area, weight, actual in remnants:
        piece = CuttingSheet.objects.create(
            kind='partial' if row.get('kind') == 'partial' else 'remnant', parent=sheet, material_name=sheet.material_name,
            material_type=sheet.material_type, grade=sheet.grade, thickness_mm=sheet.thickness_mm, length_mm=length,
            width_mm=width, area_m2=area, unit_weight_kg=weight, weight_is_actual=actual, quantity=1, uom=sheet.uom,
            ownership=sheet.ownership, customer_name=sheet.customer_name, job=sheet.job, location=text(row, 'location', 100) or sheet.location,
            rate_per_kg=sheet.rate_per_kg, item_code=sheet.item_code, created_by=who)
        SheetMovement.objects.create(sheet=piece, job=job, kind='remnant', quantity=1, weight_kg=weight, by=who,
                                     remarks=f'{issue_record.number} from {sheet.sheet_no}')
        if row.get('file_data'):
            save_file(row.get('file_name'), row.get('file_data'), user, sheet=piece)
    if scrap:
        NestingScrap.objects.create(job=job, issue=issue_record, material_type=sheet.material_type, grade=sheet.grade,
                                    thickness_mm=sheet.thickness_mm, weight_kg=scrap, ownership=sheet.ownership)
    issue_record.returned_qty += untouched
    issue_record.returned_kg = round(issue_record.returned_kg + back, 3)
    issue_record.scrap_kg = round(issue_record.scrap_kg + scrap, 3)
    issue_record.loss_kg = round(issue_record.loss_kg + loss, 3)
    if data.get('final'):
        issue_record.settled, issue_record.settled_by = True, who
    issue_record.save()
    log(job, 'return', user, f'{issue_record.number}: returned {back:g} kg, scrap {scrap:g} kg, loss {loss:g} kg'
        + (' - reconciled' if issue_record.settled else ''))


def receive_customer_material(job, data, user):
    if job.job_type != 'external' or job.material_ownership != 'customer':
        raise Refused('This job does not use customer-supplied material.')
    if job.status not in LIVE:
        raise Refused('Receive the material after the job is approved.')
    sheet = new_sheet(data, user, ownership='customer', customer_name=job.party, job=job, kind='from_customer')
    log(job, 'material_in', user, f'{sheet.sheet_no}: {sheet.quantity} sheet(s) from the customer')


def dispatch(job, data, user):
    if job.status not in LIVE:
        raise Refused('Parts can leave only for an approved job.')
    kind = 'handover' if job.job_type == 'internal' else 'delivery'
    figures = part_figures(job)
    parts = {p.id: p for p in job.parts.all()}
    lines, seen = [], set()
    for row in data.get('lines') or []:
        quantity = whole(row, 'qty', 'quantity')
        if not quantity:
            continue
        part = parts.get(row.get('part_id'))
        if not part or part.id in seen:
            raise Refused('Wrong part on the list.')
        seen.add(part.id)
        f = figures[part.id]
        ready = f['good'] - f['received'] - f['in_transit']
        if quantity > ready:
            raise Refused(f'{part.part_name}: only {max(0, ready)} cut pieces are ready.')
        lines.append({'part_id': part.id, 'qty': quantity})
    material = []
    for row in data.get('material_returned') or []:
        quantity = whole(row, 'qty', 'sheets going back')
        if not quantity:
            continue
        sheet = CuttingSheet.objects.select_for_update().filter(id=row.get('sheet_id') or 0, job=job, ownership='customer').first()
        if not sheet or quantity > sheet.quantity:
            raise Refused('That customer sheet is not available in that quantity.')
        sheet.quantity -= quantity
        sheet.save()
        weight = round(sheet.unit_weight_kg * quantity, 3)
        SheetMovement.objects.create(sheet=sheet, job=job, kind='to_customer', quantity=-quantity, weight_kg=-weight, by=name_of(user))
        material.append({'sheet_no': sheet.sheet_no, 'qty': quantity, 'weight_kg': weight,
                         'size': f'{sheet.material_type} {sheet.thickness_mm:g} mm {sheet.length_mm:g} x {sheet.width_mm:g}'})
    if not lines and not material:
        raise Refused('Enter the quantity to send.')
    record = Dispatch.objects.create(
        job=job, kind=kind, date=day(data, 'date', timezone.localdate()), lines=lines, material_returned=material,
        vehicle_no=text(data, 'vehicle_no', 40), remarks=text(data, 'remarks', 2000), issued_by=name_of(user),
        status='sent' if kind == 'handover' else 'received',
        received_by=text(data, 'received_by', 150), received_at=None if kind == 'handover' else timezone.now())
    log(job, kind, user, f"{record.number}: {sum(line['qty'] for line in lines)} pieces")
    if kind == 'handover':
        notify('production', 'Cut parts ready to collect', f'{record.number} - {job.party}. Confirm what you receive.',
               '/production/cutting', 'info', 'high')


def receive(dispatch_record, data, user):
    if dispatch_record.kind != 'handover' or dispatch_record.status != 'sent':
        raise Refused('This hand-over is not waiting for Production.')
    counted = {row.get('part_id'): row for row in data.get('lines') or []}
    lines = []
    for line in dispatch_record.lines:
        received = whole(counted[line['part_id']], 'received', 'received quantity') if line['part_id'] in counted else line['qty']
        if received > line['qty']:
            raise Refused('Received quantity cannot be more than what was handed over.')
        lines.append({**line, 'received': received})
    dispatch_record.lines, dispatch_record.status = lines, 'received'
    dispatch_record.received_by, dispatch_record.received_at = name_of(user), timezone.now()
    dispatch_record.save()
    log(dispatch_record.job, 'received', user, f'{dispatch_record.number} received by Production')


def bill_amount(job, dispatches):
    """Taxable lines for the delivered parts."""
    parts = {p.id: p for p in job.parts.all()}
    if job.rate_unit == 'job':
        already = job.dispatches.exclude(invoice_id='').exists()
        return [] if already or not job.lumpsum else [
            {'description': f'Cutting job {job.number}', 'quantity': 1, 'uom': 'Job', 'rate': job.lumpsum, 'amount': job.lumpsum}]
    totals = defaultdict(int)
    for record in dispatches:
        for line in record.lines:
            totals[line['part_id']] += line.get('received', line['qty'])
    items = []
    for part_id, pieces in totals.items():
        part = parts[part_id]
        quantity = round(pieces * part.unit_weight_kg, 3) if job.rate_unit == 'kg' else pieces
        amount = round(quantity * part.rate, 2)
        if amount > 0:
            items.append({'description': f'Cutting - {part.part_name} ({part.material_type} {part.thickness_mm:g} mm), {pieces} pcs',
                          'quantity': quantity, 'uom': 'Kg' if job.rate_unit == 'kg' else 'Nos', 'rate': part.rate, 'amount': amount})
    return items


def bill(job, data, user):
    """Send the delivered, not yet billed work to Accounts as a draft sales invoice."""
    if job.job_type != 'external':
        raise Refused('Only external job work is billed.')
    pending = list(job.dispatches.filter(kind='delivery', invoice_id=''))
    pending = [d for d in pending if d.lines]
    if not pending:
        raise Refused('There is no delivery waiting to be billed.')
    items = bill_amount(job, pending)
    if not items and not (job.rate_unit == 'job' and job.lumpsum):
        raise Refused('Enter the cutting rate on the job first (and part size when billing per kg).')
    taxable = round(sum(i['amount'] for i in items), 2)
    tax = round(taxable * job.gst_percent / 100, 2)
    interstate = bool(job.gstin) and not job.gstin.startswith('24')
    half = round(tax / 2, 2)
    count = SalesInvoice.all_objects.count() + 1
    while SalesInvoice.all_objects.filter(Q(id=f'INV-{timezone.now().year}-{count:04d}')
                                          | Q(invoice_number=f'INV-{timezone.now().year}-{count:04d}')).exists():
        count += 1
    code = f'INV-{timezone.now().year}-{count:04d}'
    if items:
        cgst = sgst = 0 if interstate else half
        igst = tax if interstate else 0
        SalesInvoice.objects.create(
            id=code, invoice_number=code, invoice_date=timezone.localdate(), due_date=timezone.localdate(),
            customer_id=job.customer_id or f'NST-{job.id}', customer_name=job.party, customer_gstin=job.gstin,
            billing_address=job.address, job_number=job.number,
            delivery_challan_number=', '.join(d.number for d in pending)[:64], items=items,
            taxable_amount=taxable, subtotal=taxable, cgst_amount=cgst, sgst_amount=sgst, igst_amount=igst,
            cgst_total=cgst, sgst_total=sgst, igst_total=igst, tax_total=tax, grand_total=round(taxable + tax, 2),
            status='Draft', payment_status='Unpaid', created_by=name_of(user))
    else:  # lump-sum job already billed once: later deliveries belong to the same invoice
        code = job.dispatches.exclude(invoice_id='').values_list('invoice_id', flat=True).first()
    Dispatch.objects.filter(pk__in=[d.pk for d in pending]).update(invoice_id=code)
    log(job, 'billed', user, f'{code} sent to Accounts')
    notify('accounting', 'Job work to bill', f'{code} - {job.party} ({job.number}).', '/accounting', 'info')


def close(job, data, user):
    if job.status not in LIVE:
        raise Refused('Only an approved job can be closed.')
    remarks = str(data.get('remarks') or '').strip()
    figures = part_figures(job)
    if job.status != 'cut':
        if not (can_approve(user) and remarks):
            raise Refused('Cutting is not complete. Only the admin can close it short, with a reason.')
    if job.issues.filter(settled=False).exists():
        raise Refused('Finish the material reconciliation (return / scrap) of every issue first.')
    if job.dispatches.filter(status='sent').exists():
        raise Refused('Production has not confirmed a hand-over yet.')
    if any(f['good'] > f['received'] for f in figures.values()):
        raise Refused('Some cut parts are not handed over / delivered yet.')
    if job.job_type == 'external':
        if job.customer_sheets.filter(quantity__gt=0).exists() and not remarks:
            raise Refused('Customer material is still in the store. Return it, or write in remarks why it stays.')
        waiting = [d for d in job.dispatches.filter(kind='delivery', invoice_id='') if d.lines]
        if waiting and (bill_amount(job, waiting) or (job.rate_unit == 'job' and job.lumpsum)):
            raise Refused('Send the delivery to Accounts for billing first.')
    job.status, job.closed_at = 'closed', timezone.now()
    job.save()
    log(job, 'closed', user, remarks)


def cancel(job, data, user):
    if job.status in ('closed', 'cancelled'):
        raise Refused('This job is already closed.')
    if job.entries.exists() or job.issues.filter(settled=False).exists():
        raise Refused('Cutting or material is in progress. Reconcile it and close the job instead.')
    if job.customer_sheets.filter(quantity__gt=0).exists():
        raise Refused('Return the customer\'s material first.')
    job.status = 'cancelled'
    job.save()
    log(job, 'cancelled', user, data.get('remarks'))


def save_file(file_name, data, user, job=None, sheet=None):
    data = str(data or '')
    if not data.startswith('data:'):
        raise Refused('Wrong file.')
    if len(data) > MAX_FILE_CHARS:
        raise Refused('The file is too big. Attach a file smaller than 1.5 MB.')
    CuttingFile.objects.create(job=job, sheet=sheet, name=str(file_name or 'file')[:200], data=data, by=name_of(user))


def attach(job, data, user):
    save_file(data.get('file_name'), data.get('file_data'), user, job=job)
    log(job, 'file', user, data.get('file_name'))


JOB_ACTIONS = {
    'submit': submit, 'approve': approve, 'reject': reject, 'revision': revision, 'plan': plan, 'start': start, 'hold': hold,
    'entry': entry, 'issue': issue, 'material-in': receive_customer_material, 'dispatch': dispatch, 'bill': bill,
    'close': close, 'cancel': cancel, 'file': attach, 'material-request': request_material,
}


# ------------------------------------------------------------------------------------------------ nesting store

def new_sheet(data, user, ownership='company', customer_name='', job=None, kind='opening', item_code='', remarks=''):
    material = text(data, 'material_type', 30, 'MS') or 'MS'
    thickness = num(data, 'thickness_mm', 'thickness', required=True)
    length, width = num(data, 'length_mm', 'length'), num(data, 'width_mm', 'width')
    quantity = whole(data, 'quantity', 'number of sheets', minimum=1, required=True)
    actual = num(data, 'unit_weight_kg', 'weight per sheet')
    area = num(data, 'area_m2', 'area') or round(length * width / 1_000_000, 4)
    if thickness <= 0:
        raise Refused('Enter the sheet thickness.')
    if not actual and area <= 0:
        raise Refused('Enter the sheet length and width, or its weight.')
    sheet = CuttingSheet.objects.create(
        kind=data.get('kind') if data.get('kind') in ('full', 'partial', 'remnant') else 'full',
        material_name=text(data, 'material_name') or f'{material} sheet {thickness:g} mm', material_type=material,
        grade=text(data, 'grade', 60), thickness_mm=thickness, length_mm=length, width_mm=width, area_m2=area,
        unit_weight_kg=actual or sheet_weight(material, thickness, area), weight_is_actual=bool(actual), quantity=quantity,
        uom=data.get('uom') if data.get('uom') in ('PCS', 'KG', 'm2') else 'PCS', ownership=ownership,
        customer_name=customer_name, job=job, location=text(data, 'location', 100), rate_per_kg=num(data, 'rate_per_kg', 'rate per kg'),
        item_code=item_code, created_by=name_of(user))
    SheetMovement.objects.create(sheet=sheet, job=job, kind=kind, quantity=quantity,
                                 weight_kg=round(sheet.unit_weight_kg * quantity, 3), by=name_of(user), remarks=remarks)
    return sheet


def add_stock(data, user):
    """Add sheets to the Nesting Store. With `item_code` they are transferred out of the main / production store."""
    wanted = None
    if data.get('request_id'):
        wanted = MaterialRequest.objects.select_for_update().filter(id=data['request_id'], status='open').first()
        if not wanted:
            raise Refused('That material request is already closed.')
    sheet = _add_sheets(data, user)
    if wanted:
        wanted.status, wanted.closed_by, wanted.sheet = 'done', name_of(user), sheet
        wanted.save()
        notify('nesting', 'Sheets received', f'{wanted.number}: {sheet.quantity} sheet(s) are in the Nesting Store ({sheet.sheet_no}).',
               f'/nesting/cutting/job/{wanted.job_id}', 'success')
    return sheet


def _add_sheets(data, user):
    item_code = text(data, 'item_code', 64)
    if not item_code:
        return new_sheet(data, user, remarks=text(data, 'remarks', 255))
    item = stock.find_item(code=item_code)
    if not item:
        raise Refused(f'Item {item_code} is not in the item master.')
    sheet = new_sheet(data, user, kind='from_store', item_code=item.item_code, remarks=text(data, 'remarks', 255))
    taken = num(data, 'store_qty', f'quantity to take from the store ({item.uom})', required=True)
    if taken <= 0:
        raise Refused(f'Enter the quantity to take from the store ({item.uom}).')
    try:
        stock.move(item.item_code, -taken, 'Transfer to Nesting', sheet.sheet_no, name=item.item_name, item=item, by=name_of(user))
    except stock.StockError as e:
        raise Refused(str(e))
    return sheet


def adjust_sheet(sheet, data, user):
    """Physical count correction, or a new location."""
    if 'location' in data:
        sheet.location = text(data, 'location', 100)
    if data.get('quantity') not in (None, ''):
        if not is_admin(user):
            raise Refused('Only the admin can correct stock quantity.', 403)
        quantity = whole(data, 'quantity', 'quantity')
        difference = quantity - sheet.quantity
        if difference:
            reason = text(data, 'remarks', 255)
            if not reason:
                raise Refused('Write why the quantity is being corrected.')
            SheetMovement.objects.create(sheet=sheet, kind='adjust', quantity=difference,
                                         weight_kg=round(difference * sheet.unit_weight_kg, 3), by=name_of(user), remarks=reason)
            sheet.quantity = quantity
    sheet.save()


# ------------------------------------------------------------------------------------------------ dashboard / reports

def summary(start, end):
    jobs = list(jobs_queryset())
    rows = [job_row(j) for j in jobs]
    alive = [r for r in rows if r['status'] != 'cancelled']
    today = timezone.localdate()
    sheets = list(CuttingSheet.objects.filter(quantity__gt=0))
    issues = MaterialIssue.objects.filter(date__gte=start, date__lte=end).select_related('sheet')
    material = defaultdict(lambda: {'issued_kg': 0, 'returned_kg': 0, 'scrap_kg': 0, 'loss_kg': 0, 'consumed_kg': 0})
    for i in issues:
        m = material[(i.sheet.material_type, i.sheet.thickness_mm)]
        m['issued_kg'] += i.weight_kg
        m['returned_kg'] += i.returned_kg
        m['scrap_kg'] += i.scrap_kg
        m['loss_kg'] += i.loss_kg
        if i.settled:
            m['consumed_kg'] += i.weight_kg - i.returned_kg

    def stock_of(items):
        return {'pieces': sum(s.quantity for s in items), 'weight_kg': round(sum(s.quantity * s.unit_weight_kg for s in items), 1)}

    def progress(job_type):
        groups = {}
        for r in (r for r in alive if r['job_type'] == job_type):
            key = r['party'] if job_type == 'internal' else (r['company_name'] or r['customer_name'])
            g = groups.setdefault(key, {'name': key, 'jobs': 0, 'required_qty': 0, 'good_qty': 0, 'received_qty': 0,
                                        'issued_kg': 0, 'scrap_kg': 0, 'billed': 0, 'paid': 0})
            g['jobs'] += 1
            for k in ('required_qty', 'good_qty', 'received_qty', 'issued_kg', 'scrap_kg'):
                g[k] = round(g[k] + r[k], 3)
        if job_type == 'external':
            owner = {j.id: (j.company_name or j.customer_name) for j in jobs if j.job_type == 'external'}
            links = {d.invoice_id: d.job_id for d in Dispatch.objects.exclude(invoice_id='')}
            for invoice in SalesInvoice.objects.filter(id__in=links):
                g = groups.get(owner.get(links[invoice.id]))
                if g:
                    g['billed'] += float(invoice.grand_total)
                    g['paid'] += float(invoice.paid_amount)
        return sorted(groups.values(), key=lambda g: g['name'])

    entries = CuttingEntry.objects.filter(date__gte=start, date__lte=end).select_related('job', 'part')
    return {
        'internal_jobs': sum(r['job_type'] == 'internal' for r in alive),
        'external_jobs': sum(r['job_type'] == 'external' for r in alive),
        'pending_approvals': sum(r['status'] == 'pending' for r in rows),
        'approved_jobs': sum(r['status'] == 'approved' for r in rows),
        'cutting_jobs': sum(r['status'] in ('cutting', 'hold') for r in rows),
        'today_qty': sum(e.good_qty for e in CuttingEntry.objects.filter(date=today)),
        'pending_qty': sum(r['pending_qty'] for r in rows if r['status'] in LIVE),
        'completed_jobs': sum(r['status'] in ('cut', 'closed') for r in rows),
        'pending_handover': sum(r['ready_qty'] + r['in_transit_qty'] for r in rows if r['job_type'] == 'internal' and r['status'] != 'cancelled'),
        'sheet_stock': stock_of([s for s in sheets if s.kind == 'full' and s.ownership == 'company']),
        'remnant_stock': stock_of([s for s in sheets if s.kind != 'full' and s.ownership == 'company']),
        'customer_stock': stock_of([s for s in sheets if s.ownership == 'customer']),
        'consumed_kg': round(sum(m['consumed_kg'] for m in material.values()), 1),
        'scrap_kg': round(sum(m['scrap_kg'] for m in material.values()), 1),
        'material': [{'material_type': k[0], 'thickness_mm': k[1], **{n: round(v, 3) for n, v in m.items()}}
                     for k, m in sorted(material.items())],
        'projects': progress('internal'),
        'customers': progress('external'),
        'daily': [{'date': e.date, 'job_number': e.job.number, 'job_type': e.job.job_type, 'party': e.job.party,
                   'part_name': e.part.part_name, 'drawing_number': e.part.drawing_number, 'thickness_mm': e.part.thickness_mm,
                   'good_qty': e.good_qty, 'rejected_qty': e.rejected_qty, 'machine': e.machine, 'operator': e.operator,
                   'material_used': e.material_used, 'remarks': e.remarks} for e in entries],
        'from_date': start, 'to_date': end,
    }


# ------------------------------------------------------------------------------------------------ views

class _Base(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def handle_exception(self, exc):
        if isinstance(exc, Refused):
            return Response({'error': str(exc)}, status=exc.code)
        return super().handle_exception(exc)


class JobList(_Base):
    def get(self, request):
        qs = jobs_queryset()
        for key in ('job_type', 'status', 'project_id'):
            value = request.query_params.get(key)
            if value:
                qs = qs.filter(**{f'{key}__in': value.split(',')})
        return Response([job_row(j) for j in qs])

    def post(self, request):
        with transaction.atomic():
            job = create_job(request.data, request.user)
        return Response(job_row(jobs_queryset().get(pk=job.pk), True), status=201)


class JobDetail(_Base):
    def _job(self, pk, lock=False):
        qs = CuttingJob.objects.select_for_update() if lock else jobs_queryset()
        job = qs.filter(pk=pk).first()
        if not job:
            raise Refused('Cutting job not found.', 404)
        return job

    def get(self, request, pk):
        return Response({**job_row(self._job(pk), True), 'can_approve': can_approve(request.user)})

    def patch(self, request, pk):
        with transaction.atomic():
            edit_job(self._job(pk, lock=True), request.data, request.user)
        return self.get(request, pk)


class JobAction(JobDetail):
    http_method_names = ['post', 'options']

    def post(self, request, pk, action):
        handler = JOB_ACTIONS.get(action)
        if not handler:
            raise Refused('Unknown action.', 404)
        with transaction.atomic():
            handler(self._job(pk, lock=True), request.data, request.user)
        return self.get(request, pk)


class Sheets(_Base):
    def get(self, request):
        qs = CuttingSheet.objects.select_related('job', 'parent').prefetch_related('files')
        return Response([sheet_row(s) for s in qs])

    def post(self, request):
        with transaction.atomic():
            sheet = add_stock(request.data, request.user)
        return Response(sheet_row(sheet), status=201)


class SheetDetail(_Base):
    def get(self, request, pk):
        sheet = CuttingSheet.objects.filter(pk=pk).first()
        if not sheet:
            raise Refused('Sheet not found.', 404)
        return Response({**sheet_row(sheet), 'movements': [
            {'kind': m.kind, 'quantity': m.quantity, 'weight_kg': m.weight_kg, 'by': m.by, 'at': m.at, 'remarks': m.remarks,
             'job_number': m.job.number if m.job_id else ''} for m in sheet.movements.select_related('job')]})

    def patch(self, request, pk):
        with transaction.atomic():
            sheet = CuttingSheet.objects.select_for_update().filter(pk=pk).first()
            if not sheet:
                raise Refused('Sheet not found.', 404)
            adjust_sheet(sheet, request.data, request.user)
        return Response(sheet_row(sheet))


class MaterialRequests(_Base):
    def get(self, request):
        return Response([request_row(r) for r in MaterialRequest.objects.select_related('job', 'sheet')])


class MaterialRequestCancel(_Base):
    def post(self, request, pk):
        record = MaterialRequest.objects.select_related('job').filter(pk=pk, status='open').first()
        if not record:
            raise Refused('That material request is already closed.', 404)
        record.status, record.closed_by = 'cancelled', name_of(request.user)
        record.save()
        return Response(request_row(record))


class Issues(_Base):
    def get(self, request):
        return Response([issue_row(i) for i in MaterialIssue.objects.select_related('job', 'sheet')])


class IssueReturn(_Base):
    def post(self, request, pk):
        with transaction.atomic():
            record = MaterialIssue.objects.select_for_update().filter(pk=pk).first()
            if not record:
                raise Refused('Material issue not found.', 404)
            return_material(record, request.data, request.user)
        return Response(issue_row(record))


class Scraps(_Base):
    def get(self, request):
        return Response([{
            'id': s.id, 'date': s.date, 'job_id': s.job_id, 'job_number': s.job.number, 'party': s.job.party,
            'material_type': s.material_type, 'grade': s.grade, 'thickness_mm': s.thickness_mm, 'weight_kg': s.weight_kg,
            'ownership': s.ownership, 'status': s.status, 'amount': s.amount, 'disposed_note': s.disposed_note,
        } for s in NestingScrap.objects.select_related('job')])


class ScrapDispose(_Base):
    def post(self, request, pk):
        record = NestingScrap.objects.filter(pk=pk, status='in_yard').first()
        if not record:
            raise Refused('That scrap is not in the yard any more.', 404)
        status = request.data.get('status')
        if status not in ('sold', 'returned', 'disposed'):
            raise Refused('Choose sold, returned to customer or disposed.')
        record.status = status
        record.amount = num(request.data, 'amount', 'amount')
        record.disposed_note = text(request.data, 'note', 255)
        record.disposed_by = name_of(request.user)
        record.save()
        return Response({'ok': True})


class Dispatches(_Base):
    def get(self, request):
        qs = Dispatch.objects.select_related('job').prefetch_related('job__parts')
        kind = request.query_params.get('kind')
        if kind:
            qs = qs.filter(kind=kind)
        return Response([dispatch_row(d) for d in qs])


class DispatchReceive(_Base):
    def post(self, request, pk):
        with transaction.atomic():
            record = Dispatch.objects.select_for_update().filter(pk=pk).first()
            if not record:
                raise Refused('Hand-over not found.', 404)
            receive(record, request.data, request.user)
        return Response(dispatch_row(record))


class FileDetail(_Base):
    def get(self, request, pk):
        record = CuttingFile.objects.filter(pk=pk).first()
        if not record:
            raise Refused('File not found.', 404)
        return Response({'name': record.name, 'data': record.data})


class Summary(_Base):
    def get(self, request):
        today = timezone.localdate()
        start = day(request.query_params, 'from_date', date(today.year, today.month, 1))
        end = day(request.query_params, 'to_date', today)
        return Response(summary(start, end))


class Settings(_Base):
    def get(self, request):
        ids = CuttingSettings.load().approver_ids
        data = {'approver_ids': ids, 'can_approve': can_approve(request.user), 'is_admin': is_admin(request.user),
                'materials': list(DENSITY_KG_M3), 'densities': [{'material': k, 'density': v} for k, v in DENSITY_KG_M3.items()],
                'approvers': [{'id': u.id, 'name': name_of(u)} for u in User.objects.filter(id__in=ids)]}
        if is_admin(request.user):  # only people who can log in can approve
            data['users'] = [{'id': u.id, 'name': name_of(u)} for u in User.objects.filter(is_active=True).order_by('first_name')
                             if u.has_usable_password()]
        return Response(data)

    def post(self, request):
        if not is_admin(request.user):
            raise Refused('Only the admin can choose the approver.', 403)
        settings = CuttingSettings.load()
        settings.approver_ids = list(User.objects.filter(id__in=request.data.get('approver_ids') or []).values_list('id', flat=True))
        settings.save()
        return self.get(request)
