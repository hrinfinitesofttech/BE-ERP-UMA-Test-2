"""API under /api/nesting/ : design parts and designs to cut, cutting works and the nesting sheet store."""
import re
from datetime import datetime

from django.db import transaction
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.approval_routes import approver_of, find_user, may_decide
from apps.core.models import Notification
from apps.core.rbac_permissions import is_admin
from apps.designer.models import DesignJob

from .models import DesignPart, NestingSheet, NestingWork, StockMovement, SheetUse


class Refused(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def name_of(user):
    return user.get_full_name() or user.get_username()


def can_approve(user):
    """The admin, or the Head of Project Management."""
    if is_admin(user):
        return True
    if getattr(user, 'role_type', '') != 'department_manager':
        return False
    dept = getattr(user, 'department', None)
    text = f"{getattr(user, 'department_id', '') or ''} {getattr(dept, 'name', dept) or ''} {getattr(user, 'department_name', '') or ''}".lower()
    return 'prj' in text or 'project' in text


def notify(department, title, message, link='/nesting', kind='info', priority='normal'):
    try:
        Notification.objects.create(title=title, message=message, type=kind, department=department,
                                    link_url=link, priority=priority)
    except Exception:
        pass


def pick(data, *keys):
    for key in keys:
        if data.get(key) not in (None, ''):
            return data.get(key)
    return None


def text(data, *keys, limit=255):
    return str(pick(data, *keys) or '').strip()[:limit]


def whole(data, label, *keys, minimum=0):
    value = pick(data, *keys)
    if value is None:
        value = 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise Refused(f'{label} must be a number.')
    if number != int(number) or number < minimum:
        raise Refused(f'{label} must be a whole number, {minimum} or more.')
    return int(number)


def size(data, label, *keys):
    try:
        number = float(pick(data, *keys) or 0)
    except (TypeError, ValueError):
        raise Refused(f'{label} must be a number.')
    if not 0 <= number < 1_000_000:
        raise Refused(f'{label} is not correct.')
    return number


def day(data, *keys):
    value = pick(data, *keys)
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        raise Refused(f'Wrong date: {value}')


def sheet_row(s):
    return {
        'id': s.id, 'sheet_no': s.sheet_no, 'material': s.material, 'grade': s.grade, 'thickness_mm': s.thickness_mm,
        'length_mm': s.length_mm, 'width_mm': s.width_mm, 'quantity': s.quantity, 'is_offcut': s.is_offcut,
        'parent_no': s.parent.sheet_no if s.parent else '', 'location': s.location, 'remarks': s.remarks,
        'customer_name': s.customer_name, 'project_id': s.project_id, 'owner': 'customer' if s.customer_name else 'company',
    }


def use_row(u):
    return {
        'id': u.id, 'sheet_id': u.sheet_id, 'sheet_no': u.sheet.sheet_no, 'material': u.sheet.material,
        'thickness_mm': u.sheet.thickness_mm, 'length_mm': u.sheet.length_mm, 'width_mm': u.sheet.width_mm,
        'customer_name': u.sheet.customer_name, 'quantity': u.quantity, 'returned_qty': u.returned_qty, 'used_qty': u.quantity - u.returned_qty,
        'by': u.by, 'at': u.at,
        'offcuts': [f'{m.sheet.sheet_no} ({m.sheet.length_mm:g} x {m.sheet.width_mm:g}) x {m.quantity}'
                    for m in u.work.movements.all() if m.kind == 'offcut' and m.sheet.parent_id == u.sheet_id],
    }


def work_row(w):
    return {
        'id': w.id, 'number': w.number, 'project_type': w.project_type, 'project_id': w.project_id,
        'design_job_id': w.design_job_id, 'design_part_id': w.design_part_id,
        'part_no': w.design_part.part_no if w.design_part else '', 'project_name': w.project_name, 'customer_name': w.customer_name, 'task_name': w.task_name,
        'quantity': w.quantity, 'done_qty': w.done_qty, 'material_note': w.material_note,
        'required_date': w.required_date, 'remarks': w.remarks, 'status': w.status,
        'requested_by': w.requested_by, 'requested_at': w.requested_at, 'decided_by': w.decided_by,
        'decided_at': w.decided_at, 'reject_reason': w.reject_reason, 'done_by': w.done_by, 'done_at': w.done_at,
        'uses': [use_row(u) for u in w.uses.all()],
    }


def works():
    return NestingWork.objects.select_related('design_part').prefetch_related('uses__sheet', 'movements__sheet')


def design_files(job):
    """The files uploaded on a design job (the attachments, else the single drawing)."""
    files = [{'name': a.get('name') or 'Drawing', 'url': a.get('url'), 'size': a.get('size') or ''}
             for a in (job.attachments or []) if isinstance(a, dict) and a.get('url')]
    if not files and job.file_url:
        files = [{'name': job.drawing_file_name or 'Drawing', 'url': job.file_url, 'size': job.file_size}]
    return files


def live_jobs():
    """Design jobs that were not deleted or turned down."""
    return DesignJob.objects.filter(deleted_at__isnull=True).exclude(status__in=['rejected', 'disapproved', 'cancelled'])


def designs():
    """Only designs that have a file (on the job or on one of its parts) and were not turned down can be cut."""
    with_parts = set(DesignPart.objects.exclude(file_url='').values_list('design_job_id', flat=True))
    return [(job, files) for job in live_jobs().order_by('-updated_at')
            if (files := design_files(job)) or job.id in with_parts]


def design_label(job):
    return ' · '.join(x for x in (job.project_number or job.job_number or job.design_job_number,
                                  job.product_name, job.customer_name) if x)


def same_party(a, b):
    return ' '.join((a or '').lower().split()) == ' '.join((b or '').lower().split())


def same_kind(a, b):
    """Same material and thickness ("SS 304" and "ss304" are the same)."""
    return (''.join((a.material or '').lower().split()) == ''.join((b.material or '').lower().split())
            and abs((a.thickness_mm or 0) - (b.thickness_mm or 0)) < 1e-6)


def check_sheet_for(work, sheet):
    """
    Customer material is used only for that customer's works; and while the customer's own sheets of the same
    material and thickness are in the store, company stock of that sheet is not used for them.
    """
    if sheet.customer_name:
        if not same_party(sheet.customer_name, work.customer_name):
            raise Refused(f'{sheet.sheet_no} is material of {sheet.customer_name}. It can be used only for '
                          f'{sheet.customer_name}\'s work.')
        return
    if not work.customer_name:
        return
    own = [x for x in NestingSheet.objects.filter(quantity__gt=0).exclude(customer_name='')
           if same_party(x.customer_name, work.customer_name) and same_kind(x, sheet)]
    if own:
        raise Refused(f'{work.customer_name} gave their own {sheet.material} {sheet.thickness_mm:g} mm material: use '
                      f'{", ".join(x.sheet_no for x in own[:5])} first. Company stock is used once it is finished.')


def take_sheet(work, sheet, qty, who):
    """Take sheets out of the store for a work."""
    check_sheet_for(work, sheet)
    if qty > sheet.quantity:
        raise Refused(f'Only {sheet.quantity} sheet(s) of {sheet.sheet_no} are in the store.')
    sheet.quantity -= qty
    sheet.save(update_fields=['quantity'])
    SheetUse.objects.create(work=work, sheet=sheet, quantity=qty, by=who)
    StockMovement.objects.create(sheet=sheet, work=work, kind='take', quantity=-qty, by=who,
                                 remarks=f'Customer material ({sheet.customer_name})' if sheet.customer_name else '')



# ------------------------------------------------------------------ store items kept at the Nesting store
STORE_PREFIX = 'item:'
PIECE_UNITS = {'NOS', 'NO', 'PCS', 'PC', 'SHEET', 'SHEETS', 'PLATE', 'PLATES'}


def store_per_sheet(item):
    """How much of the item's unit is one sheet: 1 for a NOS item, else the second unit (KG per NOS) or the weight
    from thickness x length x width. 0 when it cannot be told."""
    from apps.store import catalog as C
    uom = (item.uom or '').strip().upper()
    if uom in PIECE_UNITS:
        return 1.0
    if (item.alt_unit or '').strip().upper() in PIECE_UNITS and (item.alt_factor or 0) > 0:
        return float(item.alt_factor)
    if uom in ('KG', 'KGS'):
        return C.kg_per_piece(f'{item.material_grade} {item.sub_category} {item.item_name}',
                              item.thickness_mm, item.length_mm, item.width_mm)
    return 0.0


def store_material(item):
    """MS, SS 304, SS 316... as the nesting store writes it."""
    from apps.store import catalog as C
    g = C._grade(f'{item.material_grade} {item.sub_category} {item.item_name}')
    return {'SS304': 'SS 304', 'SS316': 'SS 316', 'SS310': 'SS 310'}.get(g, g or (item.material_grade or 'MS')[:60])


def store_thickness(item):
    if item.thickness_mm:
        return float(item.thickness_mm)
    m = re.search(r'(\d+(?:\.\d+)?)\s*mm', f'{item.variant} {item.item_name}', re.I)
    return float(m.group(1)) if m else 0.0


def store_sheet_items():
    """Store items whose Location says Nesting (on the item or on its stock), as sheets the nesting pickers list.
    Quantity = whole sheets in stock."""
    from django.db.models import Q
    from apps.store import stock as STK
    from apps.store.models import ItemMaster, StockBalance
    codes = set(StockBalance.objects.filter(location__icontains='nesting', quantity__gt=0).values_list('item_code', flat=True))
    rows = []
    items = ItemMaster.objects.exclude(status='Inactive').filter(Q(storage_location__icontains='nesting') | Q(item_code__in=codes))
    for it in items.order_by('item_code'):
        per = store_per_sheet(it)
        if per <= 0:
            continue
        stock = STK.total_for(it.item_code)
        pieces = int(stock / per + 1e-6)
        if pieces < 1:
            continue
        rows.append({
            'id': f'{STORE_PREFIX}{it.pk}', 'sheet_no': it.item_code, 'material': store_material(it),
            'grade': it.material_grade, 'thickness_mm': store_thickness(it), 'length_mm': it.length_mm or 0,
            'width_mm': it.width_mm or 0, 'quantity': pieces, 'is_offcut': False, 'parent_no': '',
            'location': it.storage_location, 'remarks': it.item_name, 'customer_name': '', 'project_id': '',
            'owner': 'company', 'source': 'store', 'item_code': it.item_code, 'item_name': it.item_name,
            'uom': it.uom, 'per_sheet': per, 'stock': stock,
        })
    return rows


def from_store(pk, qty, work, who):
    """Sheets of a store item (Location: Nesting) taken for a work: out of the store stock (KG or NOS) and into the
    nesting store lot of that item, from where the work takes them as any other sheet."""
    from apps.store import stock as STK
    from apps.store.models import ItemMaster
    item = ItemMaster.objects.select_for_update().filter(pk=pk).first()
    if not item:
        raise Refused('This store item does not exist.')
    per = store_per_sheet(item)
    if per <= 0:
        raise Refused(f'{item.item_code}: the weight of one sheet is not known. Set its size or second unit in the item master.')
    have = int(STK.total_for(item.item_code) / per + 1e-6)
    if qty > have:
        raise Refused(f'Only {have} sheet(s) of {item.item_code} are in the store.')
    material, thickness = store_material(item), store_thickness(item)
    check_sheet_for(work, NestingSheet(material=material, thickness_mm=thickness))
    out = round(qty * per, 3)
    try:
        STK.move(item.item_code, -out, 'Issue to Nesting', work.number, name=item.item_name, by=who, item=item)
    except STK.StockError as e:
        raise Refused(str(e))
    mark = f'From store {item.item_code}'
    sheet = NestingSheet.objects.select_for_update().filter(remarks=mark, is_offcut=False, customer_name='').first()
    if not sheet:
        sheet = NestingSheet.objects.create(
            material=material, grade=(item.material_grade or '')[:60], thickness_mm=thickness, length_mm=item.length_mm or 0,
            width_mm=item.width_mm or 0, quantity=0, location=(item.storage_location or 'Nesting')[:100], remarks=mark,
            created_by=who)
    sheet.quantity += qty
    sheet.save(update_fields=['quantity'])
    StockMovement.objects.create(sheet=sheet, work=work, kind='add', quantity=qty, by=who,
                                 remarks=f'{mark}: {out:g} {item.uom} ({item.item_name})'[:255])
    return sheet


def sheet_from(d, work, qty, who):
    """The sheet chosen on a form: a nesting store lot, or a store item kept at Nesting (id "item:<pk>")."""
    sid = str(pick(d, 'sheet_id', 'sheetId') or '').strip()
    if sid.startswith(STORE_PREFIX):
        return from_store(sid[len(STORE_PREFIX):], qty, work, who)
    sheet = NestingSheet.objects.select_for_update().filter(pk=sid).first() if sid.isdigit() else None
    if not sheet:
        raise Refused('Select a sheet from the store.')
    return sheet


def may_change(user, work):
    return str(user.id) == work.requested_by_id or can_approve(user)


class Base(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def handle_exception(self, exc):
        if isinstance(exc, Refused):
            return Response({'error': str(exc)}, status=exc.code)
        return super().handle_exception(exc)


class Designs(Base):
    """The design department's uploads, waiting to be nested and cut."""

    def get(self, request):
        parts = {}
        for job_id in DesignPart.objects.values_list('design_job_id', flat=True):
            parts[job_id] = parts.get(job_id, 0) + 1
        used = {}
        for w in NestingWork.objects.exclude(design_job_id='').exclude(status=NestingWork.CANCELLED):
            used.setdefault(w.design_job_id, []).append(
                {'id': w.id, 'number': w.number, 'status': w.status, 'task_name': w.task_name,
                 'quantity': w.quantity, 'done_qty': w.done_qty})
        return Response({'items': [{
            'id': job.id, 'design_job_number': job.design_job_number, 'project_id': job.project_id,
            'project_number': job.project_number, 'job_number': job.job_number, 'product_name': job.product_name,
            'customer_name': job.customer_name, 'quantity': job.quantity, 'delivery_date': job.delivery_date,
            'status': job.status, 'drawing_title': job.drawing_title, 'revision': job.active_revision,
            'remarks': job.remarks, 'designer': job.assigned_designer, 'label': design_label(job),
            'files': files, 'works': used.get(job.id, []),
            'parts_count': parts.get(job.id, 0),
        } for job, files in designs()]})


class Works(Base):
    def get(self, request):
        user = request.user
        default = can_approve(user)
        items = []
        for w in works():
            row = work_row(w)
            if w.status == NestingWork.REQUESTED:
                requester = find_user(w.requested_by_id, w.requested_by)
                approver = approver_of(requester)
                row['can_decide'] = may_decide(user, requester, default)
                row['approver_name'] = name_of(approver) if approver else ''
            items.append(row)
        return Response({'can_approve': default, 'items': items})

    def post(self, request):
        d = request.data
        kind = text(d, 'project_type', 'projectType') or 'internal'
        if kind not in ('internal', 'external'):
            raise Refused('Select Internal or External project.')
        task = text(d, 'task_name', 'taskName')
        if not task and not pick(d, 'design_part_id', 'designPartId'):
            raise Refused('Enter what has to be cut.')
        project = text(d, 'project_name', 'projectName')
        customer = text(d, 'customer_name', 'customerName', limit=200)
        project_id, design_id = text(d, 'project_id', 'projectId', limit=64), ''
        part = None
        part_id = pick(d, 'design_part_id', 'designPartId')
        if part_id:
            part = DesignPart.objects.filter(pk=part_id).first()
            if not part or not part.file_url:
                raise Refused('This part has no drawing uploaded.')
            kind = 'internal'
            d = {**d, 'design_job_id': part.design_job_id}
            task = task or f'{part.part_no} {part.part_name}'[:255]
        if kind == 'internal':
            design_id = text(d, 'design_job_id', 'designJobId', limit=64)
            job = next((j for j, _ in designs() if j.id == design_id), None)
            if not job:
                raise Refused('Select a project whose design is uploaded.')
            project, project_id, customer = design_label(job)[:255], job.project_id, job.customer_name[:200]
        if kind == 'external' and not customer:
            raise Refused('Enter the customer name.')
        quantity = whole(d, 'Quantity', 'quantity', minimum=1)
        sheet_id = pick(d, 'sheet_id', 'sheetId')
        with transaction.atomic():
            work = NestingWork.objects.create(
                project_type=kind, project_id=project_id, design_job_id=design_id, design_part=part, project_name=project,
                customer_name=customer, task_name=task, quantity=quantity,
                material_note=text(d, 'material_note', 'materialNote'), required_date=day(d, 'required_date', 'requiredDate'),
                remarks=text(d, 'remarks', limit=2000), requested_by=name_of(request.user), requested_by_id=str(request.user.id))
            if sheet_id:                                   # the plate chosen on the form: taken now, sent for approval
                who = name_of(request.user)
                count = whole(d, 'Number of sheets', 'sheets', 'sheet_quantity', 'sheetQuantity', minimum=1) \
                    if pick(d, 'sheets', 'sheet_quantity', 'sheetQuantity') is not None else 1
                sheet = sheet_from(d, work, count, who)
                take_sheet(work, sheet, count, who)
                work.status = NestingWork.REQUESTED
                work.save(update_fields=['status'])
                notify('projects', 'Plate cutting needs your approval',
                       f'{who}: {work.number} {work.task_name} x {work.quantity} on {sheet.sheet_no} '
                       f'({work.project_name or work.customer_name}).', '/nesting/cutting?tab=works', 'approval_request', 'high')
        return Response(work_row(works().get(pk=work.pk)), status=201)


class WorkDetail(Base):
    """Change or delete a cutting work (by the person who asked for it, or the approver)."""

    @transaction.atomic
    def patch(self, request, pk):
        work = NestingWork.objects.select_for_update().filter(pk=pk).first()
        if not work:
            raise Refused('This work does not exist.', 404)
        if not may_change(request.user, work):
            raise Refused('Only the person who asked for it or the approver can change this work.', 403)
        if work.status in (NestingWork.DONE, NestingWork.CANCELLED):
            raise Refused('A finished or cancelled work cannot be changed.')
        d = request.data
        has = lambda *keys: any(k in d for k in keys)
        plates_out = any(u.quantity > u.returned_qty for u in work.uses.all())
        if has('task_name', 'taskName') and not work.design_part_id:
            work.task_name = text(d, 'task_name', 'taskName')
            if not work.task_name:
                raise Refused('Enter what has to be cut.')
        if has('quantity'):
            qty = whole(d, 'Quantity', 'quantity', minimum=1)
            if qty < work.done_qty:
                raise Refused(f'{work.done_qty} are already cut; the quantity cannot be less.')
            work.quantity = qty
        if has('material_note', 'materialNote'):
            work.material_note = text(d, 'material_note', 'materialNote')
        if has('required_date', 'requiredDate'):
            work.required_date = day(d, 'required_date', 'requiredDate')
        if has('remarks'):
            work.remarks = text(d, 'remarks', limit=2000)
        if work.project_type == 'external':
            if has('project_name', 'projectName'):
                work.project_name = text(d, 'project_name', 'projectName')
            if has('customer_name', 'customerName'):
                customer = text(d, 'customer_name', 'customerName', limit=200)
                if not customer:
                    raise Refused('Enter the customer name.')
                if not same_party(customer, work.customer_name) and plates_out:
                    raise Refused('Put the plates back in the store before changing the customer.')
                work.customer_name = customer
        work.save()
        return Response(work_row(works().get(pk=work.pk)))

    @transaction.atomic
    def delete(self, request, pk):
        work = NestingWork.objects.select_for_update().filter(pk=pk).first()
        if not work:
            raise Refused('This work does not exist.', 404)
        if not may_change(request.user, work):
            raise Refused('Only the person who asked for it or the approver can delete this work.', 403)
        if work.done_qty or work.status in (NestingWork.DONE, NestingWork.CUTTING):
            raise Refused('Cutting of this work has started; it cannot be deleted.')
        if any(u.quantity > u.returned_qty for u in work.uses.all()):
            raise Refused('Put the plates back in the store first.')
        work.delete()
        return Response(status=204)


class WorkAction(Base):
    """take (plates) / submit (for approval) / accept / reject / change (plate) / done / cancel."""

    @transaction.atomic
    def post(self, request, pk, action):
        work = NestingWork.objects.select_for_update().filter(pk=pk).first()
        if not work:
            raise Refused('This work does not exist.', 404)
        user, who, d = request.user, name_of(request.user), request.data

        before_approval = (NestingWork.PLANNING, NestingWork.REJECTED)
        approved = (NestingWork.ACCEPTED, NestingWork.CUTTING)
        plates_out = any(u.quantity > u.returned_qty for u in work.uses.all())

        if action == 'submit':
            if work.status not in before_approval:
                raise Refused('This work is already sent for approval.')
            if not plates_out:
                raise Refused('Take the plate from the Sheet Store first.')
            work.status, work.reject_reason = NestingWork.REQUESTED, ''
            work.decided_by, work.decided_at = '', None
            work.requested_by, work.requested_by_id = who, str(user.id)
            notify('projects', 'Plate cutting needs your approval',
                   f'{who}: {work.number} {work.task_name} x {work.quantity} ({work.project_name or work.customer_name}).',
                   '/nesting', 'approval_request', 'high')

        elif action == 'change':
            if work.status not in approved:
                raise Refused('The plate can be changed here only after approval and before cutting is finished.')
            work.status, work.decided_by, work.decided_at = NestingWork.PLANNING, '', None

        elif action in ('accept', 'reject'):
            requester = find_user(work.requested_by_id, work.requested_by)
            if not may_decide(user, requester, can_approve(user)):
                approver = approver_of(requester)
                raise Refused(f'This request goes to {name_of(approver)} for approval.' if approver
                              else 'Only the admin or the Head of Project Management can accept or reject.', 403)
            if work.status != NestingWork.REQUESTED:
                raise Refused('This work is not waiting for approval any more.')
            work.status = NestingWork.ACCEPTED if action == 'accept' else NestingWork.REJECTED
            work.decided_by, work.decided_at = who, timezone.now()
            if action == 'reject':
                work.reject_reason = text(d, 'reason')
                if not work.reject_reason:
                    raise Refused('Write why it is rejected.')
            notify('nesting', f'Cutting work {work.status}', f'{who} {work.status} {work.number} {work.task_name}.')

        elif action == 'cancel':
            if work.status in (NestingWork.DONE, NestingWork.CANCELLED, NestingWork.CUTTING):
                raise Refused('This work cannot be cancelled now.')
            if plates_out:
                raise Refused('Put the plates back in the store first.')
            if str(user.id) != work.requested_by_id and not can_approve(user):
                raise Refused('Only the person who asked for it or the approver can cancel.', 403)
            work.status = NestingWork.CANCELLED

        elif action in ('take', 'done'):
            if action == 'take' and work.status not in before_approval:
                raise Refused('Plates are chosen before approval. Use "Change plate" to take another one.')
            if action == 'done' and (work.status not in approved or not plates_out):
                raise Refused('Cutting can be done only after the plate is taken and the work is approved.')
            if action == 'take':
                count = whole(d, 'Number of sheets', 'quantity', minimum=1)
                take_sheet(work, sheet_from(d, work, count, who), count, who)
                work.status = NestingWork.PLANNING
            else:
                qty = whole(d, 'Cut quantity', 'quantity', minimum=1)
                left = work.quantity - work.done_qty
                if qty > left:
                    raise Refused(f'Only {left} are still to be cut.')
                unused = whole(d, 'Unused sheets', 'returned', 'returned_sheets', 'returnedSheets')
                pieces = left_over_pieces(d)
                if unused or pieces:
                    out = [u for u in work.uses.select_related('sheet').order_by('-id') if u.quantity > u.returned_qty]
                    if unused >= sum(u.quantity - u.returned_qty for u in out):
                        raise Refused('At least one sheet was used for this cutting. Put back fewer unused sheets.')
                    put_back(out[0], unused, pieces, who)   # the plate taken last is the one on the machine
                work.done_qty += qty
                if work.done_qty >= work.quantity:
                    work.status, work.done_by, work.done_at = NestingWork.DONE, who, timezone.now()
                else:
                    work.status = NestingWork.CUTTING
                notify('production', 'Cutting done' if work.status == NestingWork.DONE else 'Cutting partly done',
                       f'{work.number} {work.task_name}: {work.done_qty} of {work.quantity} cut '
                       f'({work.project_name or work.customer_name}).', '/production/cutting', 'success')
        else:
            raise Refused('Unknown action.', 404)

        work.save()
        if action == 'done' and work.design_part_id:
            part = work.design_part
            cut = part_cut_qty(part)
            if cut >= part.quantity:
                notify('production', f'Part cut: {part.part_no} {part.part_name}',
                       f'All {part.quantity} pieces of {part.part_no} {part.part_name} are cut ({work.project_name}). Production can start.',
                       '/production/cutting', 'success', 'high')
        return Response(work_row(works().get(pk=work.pk)))


def left_over_pieces(d):
    """Reusable pieces left after cutting: [{length_mm, width_mm, quantity}, ...] -> [(length, width, pieces)]."""
    rows = pick(d, 'offcuts', 'leftovers') or []
    if not isinstance(rows, list):
        raise Refused('Left-over pieces must be a list.')
    pieces = []
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            continue
        qty = whole(row, f'Left-over row {n}: pieces', 'quantity', 'offcut_quantity', 'offcutQuantity')
        length = size(row, f'Left-over row {n}: length', 'length_mm', 'lengthMm', 'offcut_length_mm', 'offcutLengthMm')
        width = size(row, f'Left-over row {n}: width', 'width_mm', 'widthMm', 'offcut_width_mm', 'offcutWidthMm')
        if not qty and not length and not width:
            continue                                # an empty row on the form
        if not qty or not (length and width):
            raise Refused(f'Left-over row {n}: enter the length, width and number of pieces.')
        pieces.append((length, width, qty))
    return pieces


def put_back(use, full, pieces, who):
    """Whole sheets go back on their lot; each left-over piece becomes reusable stock of the same material."""
    if full > use.quantity - use.returned_qty:
        raise Refused(f'Only {use.quantity - use.returned_qty} sheet(s) of {use.sheet.sheet_no} are still out.')
    sheet = NestingSheet.objects.select_for_update().get(pk=use.sheet_id)
    if full:
        sheet.quantity += full
        sheet.save(update_fields=['quantity'])
        use.returned_qty += full
        use.save(update_fields=['returned_qty'])
        StockMovement.objects.create(sheet=sheet, work=use.work, kind='return', quantity=full, by=who)
    for length, width, qty in pieces:
        offcut = NestingSheet.objects.create(
            material=sheet.material, grade=sheet.grade, thickness_mm=sheet.thickness_mm, length_mm=length,
            width_mm=width, quantity=qty, is_offcut=True, parent=sheet, location=sheet.location, created_by=who,
            customer_name=sheet.customer_name, project_id=sheet.project_id)
        StockMovement.objects.create(sheet=offcut, work=use.work, kind='offcut', quantity=qty, by=who,
                                     remarks=f'Left over from {sheet.sheet_no}')


class UseReturn(Base):
    """Put back what was not used: whole sheets and / or left-over pieces."""

    @transaction.atomic
    def post(self, request, pk):
        use = SheetUse.objects.select_for_update().select_related('work', 'sheet').filter(pk=pk).first()
        if not use:
            raise Refused('This issue does not exist.', 404)
        d, who = request.data, name_of(request.user)
        if use.work.status == NestingWork.REQUESTED:
            raise Refused('This plate is waiting for approval. It can be put back after the decision.')
        full = whole(d, 'Sheets returned', 'quantity')
        length = size(d, 'Left-over length', 'offcut_length_mm', 'offcutLengthMm')
        width = size(d, 'Left-over width', 'offcut_width_mm', 'offcutWidthMm')
        pieces = whole(d, 'Left-over pieces', 'offcut_quantity', 'offcutQuantity')
        if not full and not pieces:
            raise Refused('Enter the sheets or the left-over pieces you are putting back.')
        if pieces and not (length and width):
            raise Refused('Enter the length and width of the left-over piece.')
        put_back(use, full, [(length, width, pieces)] if pieces else [], who)
        return Response(work_row(works().get(pk=use.work_id)))


def owner_of(d):
    """Blank for company stock, else the customer who brought the material."""
    owner = text(d, 'owner', limit=20).lower()
    customer = text(d, 'customer_name', 'customerName', limit=200)
    if owner == 'company':
        return ''
    if owner == 'customer' and not customer:
        raise Refused('Enter the customer whose material this is.')
    return customer


class Sheets(Base):
    def get(self, request):
        sheets = NestingSheet.objects.select_related('parent')
        history = StockMovement.objects.select_related('sheet', 'work')[:300]
        return Response({
            'items': [sheet_row(s) for s in sheets],
            # store items whose Location is the Nesting store: listed in the sheet pickers too
            'store_items': store_sheet_items(),
            'history': [{'id': m.id, 'sheet_no': m.sheet.sheet_no, 'material': m.sheet.material,
                         'thickness_mm': m.sheet.thickness_mm, 'kind': m.kind, 'quantity': m.quantity,
                         'work_number': m.work.number if m.work else '', 'by': m.by, 'at': m.at,
                         'remarks': m.remarks} for m in history],
        })

    @transaction.atomic
    def post(self, request):
        d, who = request.data, name_of(request.user)
        material = text(d, 'material', limit=60)
        thickness = size(d, 'Thickness', 'thickness_mm', 'thicknessMm')
        if not material or not thickness:
            raise Refused('Enter the material and thickness.')
        qty = whole(d, 'Number of sheets', 'quantity', minimum=1)
        reusable = str(pick(d, 'is_offcut', 'isOffcut') or '').lower() in ('1', 'true', 'yes', 'on')
        length, width = size(d, 'Length', 'length_mm', 'lengthMm'), size(d, 'Width', 'width_mm', 'widthMm')
        if reusable and not (length and width):
            raise Refused('Enter the length and width of the reusable piece.')
        customer = owner_of(d)
        sheet = NestingSheet.objects.create(
            material=material, grade=text(d, 'grade', limit=60), thickness_mm=thickness, length_mm=length, width_mm=width,
            quantity=qty, is_offcut=reusable, location=text(d, 'location', limit=100), remarks=text(d, 'remarks'),
            customer_name=customer, project_id=text(d, 'project_id', 'projectId', limit=64) if customer else '',
            created_by=who)
        StockMovement.objects.create(sheet=sheet, kind='offcut' if reusable else 'add', quantity=qty, by=who,
                                     remarks=' · '.join(x for x in (f'Customer material ({customer})' if customer else '',
                                                                    sheet.remarks) if x)[:255])
        return Response(sheet_row(sheet), status=201)


class SheetStock(Base):
    """Add more sheets to a lot, or correct the count."""

    @transaction.atomic
    def post(self, request, pk):
        sheet = NestingSheet.objects.select_for_update().filter(pk=pk).first()
        if not sheet:
            raise Refused('This sheet does not exist.', 404)
        count = whole(request.data, 'Sheets in store', 'quantity')
        change = count - sheet.quantity
        if change:
            note = text(request.data, 'remarks')
            if change < 0 and not note:
                raise Refused('Write why the stock is being reduced.')
            sheet.quantity = count
            sheet.save(update_fields=['quantity'])
            StockMovement.objects.create(sheet=sheet, kind='add' if change > 0 else 'adjust', quantity=change,
                                         by=name_of(request.user), remarks=note)
        return Response(sheet_row(sheet))


class SheetDetail(Base):
    """Change everything about a lot in the store: sheet no., material, grade, thickness, size, stock and location."""

    FIELDS = [('sheet_no', 'Sheet no.'), ('material', 'Material'), ('grade', 'Grade'), ('thickness_mm', 'Thickness'),
              ('length_mm', 'Length'), ('width_mm', 'Width'), ('location', 'Location'), ('remarks', 'Remarks'),
              ('customer_name', 'Customer material of'), ('project_id', 'Project')]

    @transaction.atomic
    def patch(self, request, pk):
        sheet = NestingSheet.objects.select_for_update().filter(pk=pk).first()
        if not sheet:
            raise Refused('This sheet does not exist.', 404)
        d, who = request.data, name_of(request.user)
        has = lambda *keys: any(k in d for k in keys)
        new = {}
        if has('sheet_no', 'sheetNo'):
            no = text(d, 'sheet_no', 'sheetNo', limit=30)
            if not no:
                raise Refused('Enter the sheet no.')
            if NestingSheet.objects.filter(sheet_no__iexact=no).exclude(pk=sheet.pk).exists():
                raise Refused(f'Sheet no. {no} is already used by another sheet.')
            new['sheet_no'] = no
        if has('material'):
            new['material'] = text(d, 'material', limit=60)
            if not new['material']:
                raise Refused('Enter the material.')
        if has('grade'):
            new['grade'] = text(d, 'grade', limit=60)
        if has('thickness_mm', 'thicknessMm'):
            new['thickness_mm'] = size(d, 'Thickness', 'thickness_mm', 'thicknessMm')
            if not new['thickness_mm']:
                raise Refused('Enter the thickness.')
        if has('length_mm', 'lengthMm'):
            new['length_mm'] = size(d, 'Length', 'length_mm', 'lengthMm')
        if has('width_mm', 'widthMm'):
            new['width_mm'] = size(d, 'Width', 'width_mm', 'widthMm')
        if has('location'):
            new['location'] = text(d, 'location', limit=100)
        if has('remarks'):
            new['remarks'] = text(d, 'remarks')
        if has('owner', 'customer_name', 'customerName'):
            new['customer_name'] = owner_of(d)
            if not new['customer_name']:
                new['project_id'] = ''
        if has('project_id', 'projectId') and new.get('customer_name', sheet.customer_name):
            new['project_id'] = text(d, 'project_id', 'projectId', limit=64)
        if sheet.is_offcut and not (new.get('length_mm', sheet.length_mm) and new.get('width_mm', sheet.width_mm)):
            raise Refused('Enter the length and width of the reusable piece.')

        changed = []
        for field, label in self.FIELDS:
            if field in new and new[field] != getattr(sheet, field):
                changed.append(f'{label} {getattr(sheet, field) or "-"} -> {new[field] or "-"}')
                setattr(sheet, field, new[field])
        if changed:
            sheet.save()
            StockMovement.objects.create(sheet=sheet, kind='edit', quantity=0, by=who, remarks='; '.join(changed)[:255])

        if has('quantity'):
            count = whole(d, 'Sheets in store', 'quantity')
            change = count - sheet.quantity
            if change:
                note = text(d, 'reason', 'stock_reason', 'stockReason')
                if change < 0 and not note:
                    raise Refused('Write why the stock is being reduced.')
                sheet.quantity = count
                sheet.save(update_fields=['quantity'])
                StockMovement.objects.create(sheet=sheet, kind='add' if change > 0 else 'adjust', quantity=change,
                                             by=who, remarks=note)
        return Response(sheet_row(NestingSheet.objects.select_related('parent').get(pk=sheet.pk)))


# ------------------------------------------------------------------------------------------------- design parts

def part_cut_qty(part):
    return sum(w.done_qty for w in part.works.all() if w.status != NestingWork.CANCELLED)


OPEN_STAGE = {NestingWork.PLANNING: 'nesting', NestingWork.REQUESTED: 'waiting', NestingWork.REJECTED: 'rejected',
              NestingWork.ACCEPTED: 'cutting', NestingWork.CUTTING: 'cutting'}


def open_work(part_works):
    """The work still running on a part (the newest one), if any."""
    return next((w for w in sorted(part_works, key=lambda w: w.id, reverse=True) if w.status in OPEN_STAGE), None)


def part_status(part, part_works):
    """
    design_pending (listed by Design, drawing not uploaded yet) / ready (drawing uploaded, nothing started) /
    nesting (plate being chosen) / waiting (for approval) / rejected / cutting (approved) / partly_cut / cut.
    """
    live = [w for w in part_works if w.status != NestingWork.CANCELLED]
    cut = sum(w.done_qty for w in live)
    if not part.file_url and not live:
        return 'design_pending', 0
    if cut >= part.quantity:
        return 'cut', cut
    work = open_work(live)
    if work:
        return OPEN_STAGE[work.status], cut
    return ('partly_cut' if cut else 'ready'), cut


def part_row(p, job=None, user=None):
    part_works = list(p.works.all())
    status, cut = part_status(p, part_works)
    work = open_work(part_works)
    current = None
    if work:
        current = {'id': work.id, 'number': work.number, 'status': work.status, 'quantity': work.quantity,
                   'done_qty': work.done_qty, 'reject_reason': work.reject_reason, 'decided_by': work.decided_by,
                   'requested_by': work.requested_by, 'sheets': [f'{u.sheet.sheet_no} x {u.quantity - u.returned_qty}'
                                                             for u in work.uses.all() if u.quantity > u.returned_qty]}
        if user is not None and work.status == NestingWork.REQUESTED:
            requester = find_user(work.requested_by_id, work.requested_by)
            approver = approver_of(requester)
            current['can_decide'] = may_decide(user, requester, can_approve(user))
            current['approver_name'] = name_of(approver) if approver else ''
    done_at = max((w.done_at for w in part_works if w.done_at), default=None)
    return {
        'id': p.id, 'design_job_id': p.design_job_id, 'part_no': p.part_no, 'part_name': p.part_name,
        'material': p.material, 'thickness_mm': p.thickness_mm, 'quantity': p.quantity, 'remarks': p.remarks,
        'file_name': p.file_name, 'file_url': p.file_url, 'file_size': p.file_size, 'revision': p.revision,
        'uploaded_by': p.uploaded_by, 'uploaded_at': p.uploaded_at,
        'status': status, 'cut_qty': cut, 'cut_at': done_at if status == 'cut' else None, 'open_work': current,
        'works': [{'id': w.id, 'number': w.number, 'status': w.status, 'quantity': w.quantity, 'done_qty': w.done_qty}
                  for w in part_works if w.status != NestingWork.CANCELLED],
        'project_number': (job.project_number or job.job_number) if job else '', 'project_id': job.project_id if job else '',
        'design_job_number': job.design_job_number if job else '', 'product_name': job.product_name if job else '',
        'customer_name': job.customer_name if job else '', 'label': design_label(job) if job else '',
    }


def part_values(data, partial=False):
    """Validated fields of one part, from camelCase or snake_case keys."""
    values = {}
    for field, keys, limit in (('part_no', ('part_no', 'partNo'), 60), ('part_name', ('part_name', 'partName'), 255),
                               ('material', ('material',), 120), ('remarks', ('remarks',), 255),
                               ('file_name', ('file_name', 'fileName'), 255), ('file_size', ('file_size', 'fileSize'), 64)):
        if not partial or any(k in data for k in keys):
            values[field] = text(data, *keys, limit=limit)
    if not partial or any(k in data for k in ('file_url', 'fileUrl')):
        values['file_url'] = str(pick(data, 'file_url', 'fileUrl') or '').strip()
    if not partial or any(k in data for k in ('thickness_mm', 'thicknessMm')):
        thickness = pick(data, 'thickness_mm', 'thicknessMm')
        values['thickness_mm'] = size(data, 'Thickness', 'thickness_mm', 'thicknessMm') if thickness is not None else None
    if not partial or 'quantity' in data:
        values['quantity'] = whole(data, 'Quantity', 'quantity', minimum=1) if pick(data, 'quantity') is not None else 1
    if 'part_name' in values and not values['part_name']:
        raise Refused('Enter the part name.')
    return values


def next_part_no(job_id, taken):
    n = len(taken) + 1
    while f'P-{n:03d}' in taken:
        n += 1
    return f'P-{n:03d}'


class Parts(Base):
    """
    GET ?design_job_id= : the parts (all jobs when not given). Parts whose drawing is not uploaded yet are only for
    Design (?pending=1); Nesting and Production see a part once its drawing is there.
    POST {design_job_id, parts: [...]} : add parts, with or without their drawing.
    """

    def get(self, request):
        job_id = request.query_params.get('design_job_id') or request.query_params.get('designJobId')
        # in the order they were uploaded: a later zip's parts come below the earlier ones
        parts = DesignPart.objects.prefetch_related('works__uses__sheet').order_by('design_job_id', 'id')
        if request.query_params.get('pending') not in ('1', 'true'):
            parts = parts.exclude(file_url='')
        jobs = {j.id: j for j in live_jobs()}
        if job_id:
            parts = parts.filter(design_job_id=job_id)
        return Response({'items': [part_row(p, jobs[p.design_job_id], request.user) for p in parts if p.design_job_id in jobs]})

    @transaction.atomic
    def post(self, request):
        d = request.data
        job_id = text(d, 'design_job_id', 'designJobId', limit=64)
        job = live_jobs().filter(pk=job_id).first()
        if not job:
            raise Refused('Select the design job.')
        rows = d.get('parts') if isinstance(d.get('parts'), list) else [d]
        if not rows:
            raise Refused('Add at least one part.')
        if len(rows) > 500:
            raise Refused('Add at most 500 parts at a time.')
        taken = set(DesignPart.objects.filter(design_job_id=job.id).values_list('part_no', flat=True))
        who, created = name_of(request.user), []
        for i, row in enumerate(rows, 1):
            try:
                values = part_values(row)
            except Refused as e:
                raise Refused(f'Row {i}: {e}')
            values['part_no'] = values['part_no'] or next_part_no(job.id, taken)
            if values['part_no'] in taken:
                raise Refused(f'Row {i}: part no. {values["part_no"]} is already in this job.')
            taken.add(values['part_no'])
            created.append(DesignPart.objects.create(design_job_id=job.id, uploaded_by=who, **values))
        ready = sum(1 for p in created if p.file_url)
        if ready:
            notify('nesting', 'New part drawings to cut',
                   f'{who} uploaded {ready} part drawing(s) for {design_label(job)}.', '/nesting/designs')
        return Response({'items': [part_row(p, job) for p in created]}, status=201)


class PartDetail(Base):
    """PATCH: change a part (a new file is a new revision). DELETE: only while nothing was cut from it."""

    def part(self, pk):
        part = DesignPart.objects.prefetch_related('works').filter(pk=pk).first()
        if not part:
            raise Refused('This part does not exist.', 404)
        return part

    @transaction.atomic
    def patch(self, request, pk):
        part = self.part(pk)
        values = part_values(request.data, partial=True)
        if values.get('part_no') == '':
            del values['part_no']
        if 'part_no' in values and values['part_no'] != part.part_no and \
                DesignPart.objects.filter(design_job_id=part.design_job_id, part_no=values['part_no']).exists():
            raise Refused(f'Part no. {values["part_no"]} is already in this job.')
        new_file = 'file_url' in values and values['file_url'] and values['file_url'] != part.file_url
        first_file = new_file and not part.file_url
        if 'file_url' in values and not values['file_url'] and part.file_url:
            raise Refused('The drawing can be replaced, not removed.')
        for field, value in values.items():
            setattr(part, field, value)
        if first_file:
            # the drawing of a part listed earlier: from now on Nesting can cut it
            part.uploaded_at, part.uploaded_by = timezone.now(), name_of(request.user)
            job = live_jobs().filter(pk=part.design_job_id).first()
            notify('nesting', 'New part drawing to cut',
                   f'{name_of(request.user)} uploaded {part.part_no} {part.part_name}'
                   f'{f" for {design_label(job)}" if job else ""}.', '/nesting/cutting')
        elif new_file:
            part.revision += 1
            part.uploaded_at, part.uploaded_by = timezone.now(), name_of(request.user)
            if any(w.status not in (NestingWork.DONE, NestingWork.CANCELLED) for w in part.works.all()):
                notify('nesting', f'Drawing changed: {part.part_no}',
                       f'{name_of(request.user)} uploaded revision {part.revision} of {part.part_no} {part.part_name}. '
                       'Check it before cutting.', '/nesting/designs', 'warning', 'high')
        part.save()
        return Response(part_row(part, live_jobs().filter(pk=part.design_job_id).first()))

    def delete(self, request, pk):
        part = self.part(pk)
        if any(w.status != NestingWork.CANCELLED for w in part.works.all()):
            raise Refused('Nesting has already started on this part, so it cannot be deleted.')
        part.delete()
        return Response(status=204)


class PartStart(Base):
    """
    Start cutting one part in one step: choose the sheet(s) from the Nesting Sheet Store and send it for approval.
    The senior / admin approves it in the approvals list; only then can the part be marked done.
    """

    @transaction.atomic
    def post(self, request, pk):
        part = DesignPart.objects.select_for_update().filter(pk=pk).first()
        if not part or not part.file_url:
            raise Refused('This part has no drawing uploaded.', 404)
        job = live_jobs().filter(pk=part.design_job_id).first()
        if not job:
            raise Refused('The design job of this part is closed.')
        part_works = list(part.works.all())
        status, cut = part_status(part, part_works)
        if status == 'cut':
            raise Refused('This part is already cut.')
        if open_work(part_works) and status != 'rejected':
            raise Refused('Cutting of this part is already started.')
        d, who = request.data, name_of(request.user)
        if not str(pick(d, 'sheet_id', 'sheetId') or '').strip():
            raise Refused('Select the sheet from the Sheet Store.')
        sheets = whole(d, 'Number of sheets', 'sheets', 'sheet_quantity', 'sheetQuantity', minimum=1)
        qty = whole(d, 'Quantity to cut', 'quantity', minimum=1) if pick(d, 'quantity') is not None else part.quantity - cut
        work = open_work(part_works)  # a rejected work is sent again with the new sheet
        if not work:
            work = NestingWork.objects.create(
                project_type='internal', project_id=job.project_id, design_job_id=job.id, design_part=part,
                project_name=design_label(job)[:255], customer_name=job.customer_name[:200],
                task_name=f'{part.part_no} {part.part_name}'[:255], quantity=qty,
                material_note=', '.join(x for x in (part.material, f'{part.thickness_mm:g} mm' if part.thickness_mm else '') if x),
                remarks=text(d, 'remarks', limit=2000), requested_by=who, requested_by_id=str(request.user.id))
        sheet = sheet_from(d, work, sheets, who)
        take_sheet(work, sheet, sheets, who)
        work.status, work.reject_reason, work.decided_by, work.decided_at = NestingWork.REQUESTED, '', '', None
        work.requested_by, work.requested_by_id = who, str(request.user.id)
        work.save()
        notify('projects', 'Plate cutting needs your approval',
               f'{who}: {part.part_no} {part.part_name} x {work.quantity} on {sheet.sheet_no} '
               f'({sheet.material} {sheet.thickness_mm:g} mm) - {design_label(job)}.', '/nesting/cutting', 'approval_request', 'high')
        part = DesignPart.objects.prefetch_related('works__uses__sheet').get(pk=part.pk)
        return Response(part_row(part, job, request.user))
