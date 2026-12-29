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

from .models import CuttingRun, DesignPart, NestingSheet, NestingWork, PartImage, SheetUse, StockMovement, WorkPart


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


def open_run(w):
    """The plate on the machine now (Start cutting pressed, End cutting not yet), if any."""
    return next((r for r in w.runs.all() if r.ended_at is None), None)


def image_row(i):
    return {'id': i.id, 'file_name': i.file_name, 'file_url': i.file_url, 'file_size': i.file_size,
            'uploaded_by': i.uploaded_by, 'uploaded_at': i.uploaded_at}


def line_row(l):
    p = l.part
    return {'id': l.id, 'part_id': p.id, 'part_no': p.part_no, 'part_name': p.part_name, 'material': p.material,
            'thickness_mm': p.thickness_mm, 'quantity': l.quantity, 'done_qty': l.done_qty,
            'file_name': p.file_name, 'file_url': p.file_url, 'revision': p.revision,
            'images': [image_row(i) for i in p.images.all()]}


def run_row(r):
    return {'id': r.id, 'plate': r.plate, 'started_at': r.started_at, 'started_by': r.started_by,
            'ended_at': r.ended_at, 'ended_by': r.ended_by, 'cut_qty': r.cut_qty, 'seconds': r.seconds}


def is_self_request(user, work):
    """Maker-checker rule: the person who created a cutting work cannot approve or reject it."""
    if work.requested_by_id and str(work.requested_by_id) == str(user.id):
        return True
    if not work.requested_by_id and work.requested_by and same_party(work.requested_by, name_of(user)):
        return True
    return False


def work_row(w, job_files_map=None):
    runs = list(w.runs.all())
    running = open_run(w)
    lines = [line_row(l) for l in w.lines.all()]
    drawing_files = []
    if w.design_part and w.design_part.file_url:
        drawing_files = [{'name': w.design_part.file_name or w.design_part.part_no, 'url': w.design_part.file_url}]
    elif lines:
        drawing_files = [{'name': l['file_name'] or l['part_no'], 'url': l['file_url']} for l in lines if l.get('file_url')]
    elif w.design_job_id:
        if job_files_map is not None:
            drawing_files = job_files_map.get(w.design_job_id, [])
        else:
            job = DesignJob.objects.filter(pk=w.design_job_id).first()
            drawing_files = design_files(job) if job else []
    source = 'part' if (w.design_part_id or lines) else ('external' if w.project_type == 'external' else 'manual_internal')
    return {
        'id': w.id, 'number': w.number, 'project_type': w.project_type, 'project_id': w.project_id,
        'design_job_id': w.design_job_id, 'design_part_id': w.design_part_id,
        'part_no': w.design_part.part_no if w.design_part else '', 'project_name': w.project_name, 'customer_name': w.customer_name, 'task_name': w.task_name,
        'quantity': w.quantity, 'done_qty': w.done_qty, 'material_note': w.material_note,
        'required_date': w.required_date, 'remarks': w.remarks, 'status': w.status,
        'requested_by': w.requested_by, 'requested_by_id': w.requested_by_id, 'requested_at': w.requested_at, 'decided_by': w.decided_by,
        'decided_at': w.decided_at, 'reject_reason': w.reject_reason, 'done_by': w.done_by, 'done_at': w.done_at,
        'checked_by': w.checked_by, 'checked_at': w.checked_at,
        'source': source, 'has_drawing': bool(drawing_files), 'drawing_files': drawing_files,
        'uses': [use_row(u) for u in w.uses.all()],
        'lines': lines,
        'runs': [run_row(r) for r in runs],
        'running_since': running.started_at if running else None,
        'cut_seconds': sum(r.seconds for r in runs if r.ended_at),
    }


def works():
    return NestingWork.objects.select_related('design_part').prefetch_related('uses__sheet', 'movements__sheet', 'lines__part__images', 'runs')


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


def material_kind(material):
    """Material family prefix for safe plate matching (SS vs MS vs GI vs AL...)."""
    m = ''.join((material or '').upper().split())
    if m.startswith('SS') or m.startswith('S.S'):
        return 'SS'
    if m.startswith('MS') or m.startswith('M.S'):
        return 'MS'
    if m.startswith('GI') or m.startswith('G.I'):
        return 'GI'
    if m.startswith('AL'):
        return 'AL'
    if m.startswith('CRC'):
        return 'CRC'
    if m.startswith('HRC'):
        return 'HRC'
    return ''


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
    if (sheet.length_mm or 0) <= 0 or (sheet.width_mm or 0) <= 0:
        raise Refused(f'Sheet {sheet.sheet_no} has no dimensions (0 × 0 mm). Edit its length and width in the Sheet Store first.')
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
        all_works = list(works())
        job_ids = {w.design_job_id for w in all_works if w.design_job_id and not w.design_part_id}
        job_files_map = {
            j.id: design_files(j)
            for j in DesignJob.objects.filter(pk__in=job_ids)
        } if job_ids else {}
        items = []
        for w in all_works:
            row = work_row(w, job_files_map=job_files_map)
            if w.status == NestingWork.REQUESTED:
                requester = find_user(w.requested_by_id, w.requested_by)
                approver = approver_of(requester)
                self_req = is_self_request(user, w)
                row['is_self_request'] = self_req
                row['can_decide'] = False if self_req else may_decide(user, requester, default)
                row['approver_name'] = name_of(approver) if approver else ''
            items.append(row)
        mine = approver_of(user)
        # who the user's own requests go to: their approver, else the admin / Head of Project Management
        return Response({'can_approve': default, 'items': items, 'my_approver': name_of(mine) if mine else ''})

    def post(self, request):
        d = request.data
        if isinstance(pick(d, 'parts'), list):
            # parts of one project chosen together for one plate: sent for approval at once
            job = live_jobs().filter(pk=text(d, 'design_job_id', 'designJobId', limit=64)).first()
            if not job:
                raise Refused('Select a project whose design is uploaded.')
            with transaction.atomic():
                work = parts_work(request, job, pick(d, 'parts'), d)
            return Response(work_row(works().get(pk=work.pk)), status=201)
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
            if part:
                if any(l.work.status in OPEN_STATUSES and l.work_id != work.id for l in part.lines.select_related('work')):
                    raise Refused(f'{part.part_no} is already in a cutting work.')
                WorkPart.objects.create(work=work, part=part, quantity=quantity)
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
        if has('quantity') and work.lines.exists():
            if whole(d, 'Quantity', 'quantity', minimum=1) != work.quantity:
                raise Refused('The quantity of a work of design parts comes from its parts.')
        elif has('quantity'):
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
    """
    take (plates) / submit (for approval) / accept / reject / change (plate) / cancel /
    start (plate on the machine: the timer starts) / end (machine stopped: the timer stops, and what is cut) /
    done (what is cut, without the timer).
    """

    @transaction.atomic
    def post(self, request, pk, action):
        work = NestingWork.objects.select_for_update().filter(pk=pk).first()
        if not work:
            raise Refused('This work does not exist.', 404)
        user, who, d = request.user, name_of(request.user), request.data

        before_approval = (NestingWork.PLANNING, NestingWork.REJECTED)
        approved = (NestingWork.ACCEPTED, NestingWork.CUTTING)
        plates_out = any(u.quantity > u.returned_qty for u in work.uses.all())
        has_parts = work.lines.exists()
        running = work.runs.filter(ended_at__isnull=True).first()

        if action in ('submit', 'take') and work.status == NestingWork.REJECTED and has_parts:
            raise Refused('This request was rejected. Select the parts again in the project and send a new request.')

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
            if running:
                raise Refused('The plate is on the machine. Press "End cutting" first.')
            work.status, work.decided_by, work.decided_at = NestingWork.PLANNING, '', None

        elif action in ('accept', 'reject'):
            if is_self_request(user, work):
                raise Refused('You cannot approve or reject a cutting work you created yourself. Ask another approver.', 403)
            requester = find_user(work.requested_by_id, work.requested_by)
            if not may_decide(user, requester, can_approve(user)):
                approver = approver_of(requester)
                raise Refused(f'This request goes to {name_of(approver)} for approval.' if approver
                              else 'Only the admin or the Head of Project Management can accept or reject.', 403)
            if work.status != NestingWork.REQUESTED:
                raise Refused('This work is not waiting for approval any more.')
            if action == 'accept':
                if work.project_type == 'internal' and not work.lines.exists() and not work.design_part_id:
                    job = DesignJob.objects.filter(pk=work.design_job_id).first() if work.design_job_id else None
                    if not (job and design_files(job)):
                        raise Refused('Upload a drawing on the design job (or cut the uploaded parts from the Projects tab) before approving this internal cutting work.')
                if pick(d, 'checked', 'drawings_checked', 'drawingsChecked') is not True:
                    raise Refused('Open the drawings / job specifications, check them and tick the confirmation box before approving.')
                approval_remarks = text(d, 'remarks', 'approval_remarks', 'approvalRemarks', 'notes', limit=500)
                if len(approval_remarks) < 3:
                    raise Refused('Write approval remarks (at least 3 characters) before approving.')
                work.checked_by, work.checked_at = who, timezone.now()
                stamp = f'[Approved by {who}: {approval_remarks}]'
                work.remarks = f'{work.remarks}\n{stamp}'.strip() if work.remarks else stamp
            work.status = NestingWork.ACCEPTED if action == 'accept' else NestingWork.REJECTED
            work.decided_by, work.decided_at = who, timezone.now()
            if action == 'reject':
                work.reject_reason = text(d, 'reason')
                if not work.reject_reason:
                    raise Refused('Write why it is rejected.')
                # the plate goes back to the store; the parts can be chosen again
                for u in work.uses.select_related('sheet').order_by('id'):
                    if u.quantity > u.returned_qty:
                        put_back(u, u.quantity - u.returned_qty, [], who)
            notify('nesting', f'Cutting work {work.status}', f'{who} {work.status} {work.number} {work.task_name}'
                   f'{f": {work.reject_reason}" if action == "reject" else ""}.', '/nesting/cutting?tab=works')

        elif action == 'cancel':
            if work.status in (NestingWork.DONE, NestingWork.CANCELLED, NestingWork.CUTTING):
                raise Refused('This work cannot be cancelled now.')
            requester = find_user(work.requested_by_id, work.requested_by)
            is_owner = str(user.id) == work.requested_by_id or (not work.requested_by_id and work.requested_by and same_party(work.requested_by, name_of(user)))
            can_cancel = is_owner or can_approve(user) or may_decide(user, requester, can_approve(user))
            if not can_cancel:
                raise Refused('Only the person who asked for it or the approver can cancel.', 403)
            if plates_out:
                if work.status == NestingWork.REQUESTED:
                    # Withdrawing a pending approval request releases its held plate(s) back to the store
                    for u in work.uses.select_related('sheet').order_by('id'):
                        if u.quantity > u.returned_qty:
                            put_back(u, u.quantity - u.returned_qty, [], who)
                else:
                    raise Refused('Put the plates back in the store first.')
            work.status = NestingWork.CANCELLED
            work.reject_reason = text(d, 'reason') or ('Withdrawn by requester' if is_owner else '')
            notify('nesting', f'Cutting work withdrawn: {work.number}' if plates_out else f'Cutting work cancelled: {work.number}',
                   (f'{who} withdrew {work.number} {work.task_name}; plate(s) returned to Sheet Store.'
                    if plates_out else f'{who} cancelled {work.number} {work.task_name}.'),
                   '/nesting/cutting?tab=works')

        elif action == 'take':
            if work.status not in before_approval:
                raise Refused('Plates are chosen before approval. Use "Change plate" to take another one.')
            count = whole(d, 'Number of sheets', 'quantity', minimum=1)
            take_sheet(work, sheet_from(d, work, count, who), count, who)
            work.status = NestingWork.PLANNING

        elif action == 'start':
            if work.status not in approved:
                raise Refused('Cutting can start only after the work is approved.' if work.status == NestingWork.REQUESTED
                              else 'This work is not approved for cutting.')
            if not plates_out:
                raise Refused('No plate is out for this work. Use "Change plate" to take one.')
            if running:
                raise Refused(f'Cutting is already running since {timezone.localtime(running.started_at):%H:%M}.')
            plate = ', '.join(f'{u.sheet.sheet_no} x {u.quantity - u.returned_qty}' for u in work.uses.select_related('sheet')
                              if u.quantity > u.returned_qty)
            CuttingRun.objects.create(work=work, plate=plate[:255], started_at=timezone.now(), started_by=who)
            work.status = NestingWork.CUTTING
            notify('production', 'Plate cutting started', f'{who} started {work.number} {work.task_name} on {plate}.',
                   '/nesting/cutting?tab=works')

        elif action in ('end', 'done'):
            if action == 'end' and not running:
                raise Refused('Cutting is not running. Press "Start cutting" first.')
            if work.status not in approved or not plates_out:
                raise Refused('Cutting can be done only after the plate is taken and the work is approved.')
            cut = finish(work, d, who, require_some=(action == 'done'))
            if running:
                running.ended_at, running.ended_by, running.cut_qty = timezone.now(), who, cut
                running.save(update_fields=['ended_at', 'ended_by', 'cut_qty'])
        else:
            raise Refused('Unknown action.', 404)

        work.save()
        return Response(work_row(works().get(pk=work.pk)))


def finish(work, d, who, require_some=True):
    """
    What was cut: pieces of each part ({parts: [{line_id, quantity}]}, or quantity for a work of one part / no part),
    unused full sheets and reusable left-over pieces put back. Returns the pieces cut.
    """
    lines = list(work.lines.select_related('part').select_for_update())
    amounts = {}
    if lines:
        given = pick(d, 'parts', 'lines')
        if isinstance(given, list):
            by_id = {l.id: l for l in lines}
            by_part = {l.part_id: l for l in lines}
            for n, row in enumerate(given, 1):
                if not isinstance(row, dict):
                    continue
                lid, pid = pick(row, 'line_id', 'lineId', 'id'), pick(row, 'part_id', 'partId')
                line = by_id.get(int(lid)) if str(lid or '').isdigit() else by_part.get(int(pid)) if str(pid or '').isdigit() else None
                if not line:
                    raise Refused(f'Row {n}: this part is not in {work.number}.')
                amounts[line.id] = whole(row, f'{line.part.part_no}: pieces cut', 'quantity')
        elif len(lines) == 1:
            amounts[lines[0].id] = whole(d, 'Cut quantity', 'quantity')
        else:
            raise Refused('Enter the pieces cut for each part.')
        for line in lines:
            left = line.quantity - line.done_qty
            if amounts.get(line.id, 0) > left:
                raise Refused(f'{line.part.part_no}: only {left} piece(s) are still to be cut.')
        total = sum(amounts.values())
    else:
        total = whole(d, 'Cut quantity', 'quantity')
        if total > work.quantity - work.done_qty:
            raise Refused(f'Only {work.quantity - work.done_qty} are still to be cut.')
    if require_some and total < 1:
        raise Refused('Enter how many pieces are cut.')

    unused = whole(d, 'Unused sheets', 'returned', 'returned_sheets', 'returnedSheets')
    pieces = left_over_pieces(d)
    if unused or pieces:
        out = [u for u in work.uses.select_related('sheet').order_by('-id') if u.quantity > u.returned_qty]
        if total and unused >= sum(u.quantity - u.returned_qty for u in out):
            raise Refused('At least one sheet was used for this cutting. Put back fewer unused sheets.')
        put_back(out[0], unused, pieces, who)   # the plate taken last is the one on the machine

    done_parts = []
    for line in lines:
        q = amounts.get(line.id, 0)
        if q:
            line.done_qty += q
            line.save(update_fields=['done_qty'])
            if part_cut_qty(DesignPart.objects.prefetch_related('lines__work').get(pk=line.part_id)) >= line.part.quantity:
                done_parts.append(line.part)
    work.done_qty = sum(l.done_qty for l in lines) if lines else work.done_qty + total
    if work.done_qty >= work.quantity:
        work.status, work.done_by, work.done_at = NestingWork.DONE, who, timezone.now()
    else:
        work.status = NestingWork.CUTTING
    if total:
        notify('production', 'Cutting done' if work.status == NestingWork.DONE else 'Cutting partly done',
               f'{work.number} {work.task_name}: {work.done_qty} of {work.quantity} cut '
               f'({work.project_name or work.customer_name}).', '/production/cutting', 'success')
    for part in done_parts:
        notify('production', f'Part cut: {part.part_no} {part.part_name}',
               f'All {part.quantity} pieces of {part.part_no} {part.part_name} are cut ({work.project_name}). Production can start.',
               '/production/cutting', 'success', 'high')
    return total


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
        if length <= 0 or width <= 0:
            raise Refused('Enter the length and width (mm) of the sheet — both must be greater than 0.')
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
        if has('length_mm', 'lengthMm') or has('width_mm', 'widthMm') or sheet.is_offcut:
            if new.get('length_mm', sheet.length_mm) <= 0 or new.get('width_mm', sheet.width_mm) <= 0:
                raise Refused('Enter the length and width (mm) of the sheet — both must be greater than 0.')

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

OPEN_STATUSES = (NestingWork.PLANNING, NestingWork.REQUESTED, NestingWork.ACCEPTED, NestingWork.CUTTING)


def live_lines(part):
    """The part's lines in works that were not cancelled (prefetch lines__work)."""
    return [l for l in part.lines.all() if l.work.status != NestingWork.CANCELLED]


def part_cut_qty(part):
    return sum(l.done_qty for l in live_lines(part))


def open_line(part):
    """The part's line in a work still running (the newest), if any."""
    return next((l for l in sorted(part.lines.all(), key=lambda l: l.work_id, reverse=True)
                 if l.work.status in OPEN_STATUSES), None)


def part_status(part):
    """
    design_pending (drawing not uploaded yet) / ready (to cut) / waiting (for approval) / approved (ready to start on
    the machine) / cutting (timer running) / rejected (last request turned down: select it again) / partly_cut / cut.
    """
    live = live_lines(part)
    cut = sum(l.done_qty for l in live)
    if not part.file_url and not live:
        return 'design_pending', 0
    if cut >= part.quantity:
        return 'cut', cut
    line = open_line(part)
    if line:
        w = line.work
        if w.status == NestingWork.PLANNING:
            return 'nesting', cut
        if w.status == NestingWork.REQUESTED:
            return 'waiting', cut
        return ('cutting' if open_run(w) else 'approved'), cut
    last = max(live, key=lambda l: l.work_id, default=None)
    if last and last.work.status == NestingWork.REJECTED:
        return 'rejected', cut
    return ('partly_cut' if cut else 'ready'), cut


def part_row(p, job=None, user=None):
    status, cut = part_status(p)
    line = open_line(p)
    current = None
    if line:
        work = line.work
        running = open_run(work)
        current = {'id': work.id, 'number': work.number, 'status': work.status, 'quantity': line.quantity,
                   'done_qty': line.done_qty, 'decided_by': work.decided_by, 'requested_by': work.requested_by,
                   'running_since': running.started_at if running else None, 'parts_in_work': len(work.lines.all()),
                   'sheets': [f'{u.sheet.sheet_no} x {u.quantity - u.returned_qty}'
                              for u in work.uses.all() if u.quantity > u.returned_qty]}
        if user is not None and work.status == NestingWork.REQUESTED:
            requester = find_user(work.requested_by_id, work.requested_by)
            approver = approver_of(requester)
            current['can_decide'] = may_decide(user, requester, can_approve(user))
            current['approver_name'] = name_of(approver) if approver else ''
    live = live_lines(p)
    last = max(live, key=lambda l: l.work_id, default=None)
    done_at = max((l.work.done_at for l in live if l.work.done_at), default=None)
    return {
        'id': p.id, 'design_job_id': p.design_job_id, 'part_no': p.part_no, 'part_name': p.part_name,
        'material': p.material, 'thickness_mm': p.thickness_mm, 'quantity': p.quantity, 'remarks': p.remarks,
        'file_name': p.file_name, 'file_url': p.file_url, 'file_size': p.file_size, 'revision': p.revision,
        'uploaded_by': p.uploaded_by, 'uploaded_at': p.uploaded_at, 'images': [image_row(i) for i in p.images.all()],
        'status': status, 'cut_qty': cut, 'left_qty': max(0, p.quantity - cut),
        'cut_at': done_at if status == 'cut' else None, 'open_work': current,
        'reject_reason': last.work.reject_reason if status == 'rejected' else '',
        'rejected_by': last.work.decided_by if status == 'rejected' else '',
        'works': [{'id': l.work.id, 'number': l.work.number, 'status': l.work.status, 'quantity': l.quantity,
                   'done_qty': l.done_qty} for l in live],
        'project_number': (job.project_number or job.job_number) if job else '', 'project_id': job.project_id if job else '',
        'design_job_number': job.design_job_number if job else '', 'product_name': job.product_name if job else '',
        'customer_name': job.customer_name if job else '', 'label': design_label(job) if job else '',
    }


PART_PREFETCH = ('lines__work__uses__sheet', 'lines__work__runs', 'lines__work__lines', 'images')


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
        parts = DesignPart.objects.prefetch_related(*PART_PREFETCH).order_by('design_job_id', 'id')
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
        part = DesignPart.objects.prefetch_related(*PART_PREFETCH).filter(pk=pk).first()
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
            if any(l.work.status in OPEN_STATUSES for l in part.lines.all()):
                notify('nesting', f'Drawing changed: {part.part_no}',
                       f'{name_of(request.user)} uploaded revision {part.revision} of {part.part_no} {part.part_name}. '
                       'Check it before cutting.', '/nesting/designs', 'warning', 'high')
        part.save()
        return Response(part_row(part, live_jobs().filter(pk=part.design_job_id).first()))

    def delete(self, request, pk):
        part = self.part(pk)
        if live_lines(part):
            raise Refused('Nesting has already started on this part, so it cannot be deleted.')
        part.delete()
        return Response(status=204)


IMAGE_TYPES = ('png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'pdf', 'dxf', 'dwg')
MAX_IMAGES = 30
APPROVED_STATUSES = (NestingWork.ACCEPTED, NestingWork.CUTTING, NestingWork.DONE)


class PartImages(Base):
    """POST {file_url, file_name, file_size}: add a picture / PDF / DXF to a part (uploaded first to /design-files/)."""

    @transaction.atomic
    def post(self, request, pk):
        part = DesignPart.objects.select_for_update().filter(pk=pk).first()
        if not part:
            raise Refused('This part does not exist.', 404)
        d = request.data
        url = str(pick(d, 'file_url', 'fileUrl') or '').strip()
        name = text(d, 'file_name', 'fileName') or 'image.png'
        # only files kept by this ERP: a link can never point somewhere else or run a script
        if '/api/design-files/' not in url or not re.match(r'^(https?://[^\s]+|/api/[^\s]+)$', url):
            raise Refused('Upload the file first.')
        if name.rsplit('.', 1)[-1].lower() not in IMAGE_TYPES:
            raise Refused('Add a picture (PNG, JPG), a PDF or a DXF / DWG file.')
        if part.images.count() >= MAX_IMAGES:
            raise Refused(f'A part can have at most {MAX_IMAGES} images.')
        who = name_of(request.user)
        PartImage.objects.create(part=part, file_name=name, file_url=url, file_size=text(d, 'file_size', 'fileSize', limit=64),
                                 uploaded_by=who)
        waiting = [l.work for l in part.lines.select_related('work') if l.work.status == NestingWork.REQUESTED]
        for work in waiting:
            notify('projects', f'New image for {work.number}', f'{who} added {name} to {part.part_no} {part.part_name}. '
                   'Check it before approving.', f'/nesting/cutting?check={work.pk}', 'approval_request')
        part = DesignPart.objects.prefetch_related(*PART_PREFETCH).get(pk=part.pk)
        return Response(part_row(part, live_jobs().filter(pk=part.design_job_id).first(), request.user), status=201)


class PartImageDetail(Base):
    """DELETE: take an image off a part, while no approved work of the part relies on it."""

    @transaction.atomic
    def delete(self, request, pk):
        image = PartImage.objects.select_related('part').filter(pk=pk).first()
        if not image:
            raise Refused('This image does not exist.', 404)
        checked = [l.work for l in image.part.lines.select_related('work')
                   if l.work.status in APPROVED_STATUSES and l.work.checked_at and l.work.checked_at >= image.uploaded_at]
        if checked:
            raise Refused(f'{checked[0].number} was approved with this image, so it stays.')
        image.delete()
        return Response(status=204)


def parts_task(parts):
    """What a work cuts, in a few words: "P-001 Side plate" or "3 parts: P-001, P-002, P-003"."""
    if len(parts) == 1:
        return f'{parts[0].part_no} {parts[0].part_name}'[:255]
    return f'{len(parts)} parts: {", ".join(p.part_no for p in parts)}'[:255]


def chosen_parts(job, rows):
    """[(part, pieces)] from [{part_id, quantity}]: parts of this job with a drawing, not cut and not in a running work."""
    if not isinstance(rows, list) or not rows:
        raise Refused('Select the parts to cut.')
    out, seen = [], set()
    for n, row in enumerate(rows, 1):
        row = row if isinstance(row, dict) else {'part_id': row}
        pid = pick(row, 'part_id', 'partId', 'id')
        part = DesignPart.objects.prefetch_related(*PART_PREFETCH).filter(pk=pid, design_job_id=job.id).first() \
            if str(pid or '').isdigit() else None
        if not part:
            raise Refused(f'Row {n}: this part is not in {job.project_number or job.design_job_number}.')
        if part.id in seen:
            continue
        seen.add(part.id)
        if not part.file_url:
            raise Refused(f'{part.part_no}: the drawing is not uploaded yet.')
        line = open_line(part)
        if line:
            raise Refused(f'{part.part_no} is already in cutting work {line.work.number}.')
        left = part.quantity - part_cut_qty(part)
        if left <= 0:
            raise Refused(f'{part.part_no} is already cut.')
        qty = whole(row, f'{part.part_no}: pieces', 'quantity', minimum=1) if pick(row, 'quantity') is not None else left
        if qty > left:
            raise Refused(f'{part.part_no}: only {left} piece(s) are still to be cut.')
        out.append((part, qty))
    return out


def parts_work(request, job, rows, d):
    """
    The parts chosen together on one plate: one work, the plate taken from the store now, and sent for approval
    (to the person set as the requester's approver, else the admin / Head of Project Management).
    """
    chosen = chosen_parts(job, rows)
    if not str(pick(d, 'sheet_id', 'sheetId') or '').strip():
        raise Refused('Select the plate from the Sheet Store.')
    who = name_of(request.user)
    sheets = whole(d, 'Number of sheets', 'sheets', 'sheet_quantity', 'sheetQuantity', minimum=1) \
        if pick(d, 'sheets', 'sheet_quantity', 'sheetQuantity') is not None else 1
    parts = [p for p, _ in chosen]
    part_kinds = sorted({material_kind(p.material) for p in parts if material_kind(p.material)})
    if len(part_kinds) > 1:
        raise Refused(f'Selected parts mix different materials ({", ".join(part_kinds)}). Put parts of one material on each plate.')
    missing_thk = [p.part_no for p in parts if not p.thickness_mm or p.thickness_mm <= 0]
    if missing_thk:
        raise Refused(f'Thickness is missing for {", ".join(missing_thk)}. Set the thickness in Design Parts before sending for cutting.')
    part_thks = sorted({round(float(p.thickness_mm), 4) for p in parts})
    if len(part_thks) > 1:
        labels = ', '.join(f'{t:g} mm' for t in part_thks)
        raise Refused(f'Selected parts have different thicknesses ({labels}). Put parts of the same thickness on each plate.')
    work = NestingWork.objects.create(
        project_type='internal', project_id=job.project_id, design_job_id=job.id,
        design_part=parts[0] if len(parts) == 1 else None, project_name=design_label(job)[:255],
        customer_name=job.customer_name[:200], task_name=parts_task(parts), quantity=sum(q for _, q in chosen),
        material_note=', '.join(sorted({x for p in parts for x in (p.material, f'{p.thickness_mm:g} mm' if p.thickness_mm else '') if x})),
        required_date=day(d, 'required_date', 'requiredDate'), remarks=text(d, 'remarks', limit=2000),
        requested_by=who, requested_by_id=str(request.user.id), status=NestingWork.REQUESTED)
    for part, qty in chosen:
        WorkPart.objects.create(work=work, part=part, quantity=qty)
    sheet = sheet_from(d, work, sheets, who)
    sheet_kind = material_kind(sheet.material)
    if sheet_kind and part_kinds and sheet_kind not in part_kinds:
        raise Refused(f'Plate {sheet.sheet_no} is {sheet.material}, but the selected part(s) are {", ".join(part_kinds)}. Choose a matching plate.')
    if sheet.thickness_mm and part_thks and abs(float(sheet.thickness_mm) - part_thks[0]) > 1e-6:
        raise Refused(f'Plate {sheet.sheet_no} is {sheet.thickness_mm:g} mm, but the selected part(s) are {part_thks[0]:g} mm. Choose a matching plate.')
    take_sheet(work, sheet, sheets, who)
    approver = approver_of(request.user)
    notify('projects', 'Plate cutting needs your approval',
           f'{who}: {work.number} {work.task_name} ({work.quantity} pcs) on {sheet.sheet_no} '
           f'({sheet.material} {sheet.thickness_mm:g} mm) - {design_label(job)}'
           f'{f" · for {name_of(approver)}" if approver else ""}.', '/nesting/cutting?tab=works', 'approval_request', 'high')
    return work


class PartStart(Base):
    """One part on its own plate: the same as choosing that one part in the project and sending it for approval."""

    @transaction.atomic
    def post(self, request, pk):
        part = DesignPart.objects.filter(pk=pk).first()
        if not part or not part.file_url:
            raise Refused('This part has no drawing uploaded.', 404)
        job = live_jobs().filter(pk=part.design_job_id).first()
        if not job:
            raise Refused('The design job of this part is closed.')
        d = request.data
        row = {'part_id': part.id}
        if pick(d, 'quantity') is not None:
            row['quantity'] = pick(d, 'quantity')
        parts_work(request, job, [row], d)
        part = DesignPart.objects.prefetch_related(*PART_PREFETCH).get(pk=part.pk)
        return Response(part_row(part, job, request.user))
