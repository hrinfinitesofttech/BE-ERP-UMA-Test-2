"""One place that moves store stock.

Every inward / outward (opening stock, GRN, QC acceptance, material issue, return, transfer, adjustment) goes through
`move()`, so that:
  * the item is found by its exact code (never "a code that contains this text", which used to hit the wrong item),
  * stock never goes below zero (an issue for more than is in stock is refused, not clamped to 0),
  * the item's stock is the SUM of its rows in all warehouses,
  * every movement leaves a stock-ledger line with the item's closing stock.
"""
import uuid
from datetime import datetime

from django.db import transaction
from django.db.models import Q, Sum

from .models import ItemMaster, StockBalance, StockLedgerEntry

PENDING_GRN = {'inspection pending', 'pending', 'pending qc', 'qc pending', 'awaiting qc', 'under inspection', 'draft'}


class StockError(Exception):
    """A movement that cannot happen (no such item, not enough stock). The message is shown to the user."""


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def line_value(line, *keys):
    """First non-empty value among camelCase / snake_case spellings of the given keys."""
    if not isinstance(line, dict):
        return None
    for k in keys:
        for kk in (k, ''.join('_' + c.lower() if c.isupper() else c for c in k)):
            v = line.get(kk)
            if v not in (None, ''):
                return v
    return None


def find_item(code='', item_id='', name=''):
    """The item master for a line: exact code, then exact id, then exact name (case-insensitive). None if unknown."""
    code, item_id, name = str(code or '').strip(), str(item_id or '').strip(), str(name or '').split(' (')[0].strip()
    qs = ItemMaster.objects.all()
    for q in ([Q(item_code__iexact=code)] if code else []) + ([Q(id__iexact=item_id), Q(item_code__iexact=item_id)] if item_id else []) \
            + ([Q(item_name__iexact=name)] if name else []):
        it = qs.filter(q).first()
        if it:
            return it
    return None


def resolve_code(line):
    """The stock code for an item line. Uses the item master when the line names one; else the code on the line."""
    code = line_value(line, 'itemCode', 'partNumber', 'materialCode')
    item_id = line_value(line, 'itemId')
    name = line_value(line, 'itemName', 'description')
    it = find_item(code, item_id, name)
    if it:
        return it.item_code, it.item_name, it
    code = str(code or item_id or '').strip()
    if not code and name:
        # no code at all: an existing stock row with exactly this name
        row = StockBalance.objects.filter(item_name__iexact=str(name).split(' (')[0].strip()).first()
        if row:
            return row.item_code, row.item_name, None
    return code, str(name or code).split(' (')[0].strip(), None


def rows_for(code):
    return StockBalance.objects.filter(item_code__iexact=code)


def total_for(code):
    if not code:
        return 0.0
    return _f(rows_for(code).aggregate(s=Sum('quantity'))['s'])


def _new_row(code, name, warehouse_id, warehouse_name, rate, item=None):
    wid = str(warehouse_id or 'WH-001')
    rid = f"stk-{code.lower()}-{wid.lower()}"[:64]
    if StockBalance.all_objects.filter(id=rid).exists():
        old = StockBalance.all_objects.get(id=rid)
        if not old.is_active:               # a soft-deleted row comes back, empty
            old.is_active, old.deleted_at, old.quantity, old.available_quantity, old.reserved_quantity = True, None, 0, 0, 0
            old.save()
            return old
        rid = f"stk-{uuid.uuid4().hex[:12]}"
    return StockBalance.objects.create(
        id=rid, item_id=(item.id if item else code), item_code=code, item_name=name or code,
        category=(item.category if item else 'Raw Material') or 'Raw Material', uom=(item.uom if item else 'Kg') or 'Kg',
        warehouse_id=wid, warehouse_name=warehouse_name or wid, batch_lot='', quantity=0, available_quantity=0,
        reserved_quantity=0, unit_rate=_f(rate) or _f(item.unit_cost if item else 0), total_value=0)


def _save_row(row, qty):
    row.quantity = max(0.0, round(qty, 6))
    row.available_quantity = max(0.0, row.quantity - _f(row.reserved_quantity))
    row.total_value = row.quantity * _f(row.unit_rate)
    row.save()


@transaction.atomic
def move(code, qty, txn_type, reference, warehouse_id='', warehouse_name='', name='', rate=0, date='', by='', item=None,
         ledger_id=None, sealed=False):
    """Add (qty > 0) or take out (qty < 0) stock of one item. Outward takes from the given warehouse first, then from
    the item's other warehouses; it is refused when the item does not have enough in total."""
    code = str(code or '').strip()
    if not code:
        raise StockError('Item code missing on a stock line.')
    qty = _f(qty)
    if qty == 0:
        return total_for(code)
    rows = list(rows_for(code).select_for_update().order_by('id'))
    name = name or (rows[0].item_name if rows else '') or (item.item_name if item else code)
    wid = str(warehouse_id or '').strip()
    if qty > 0:
        row = next((r for r in rows if wid and r.warehouse_id.lower() == wid.lower()), None) or \
            (rows[0] if rows and not wid else None) or _new_row(code, name, wid, warehouse_name, rate, item)
        if _f(rate) and not _f(row.unit_rate):
            row.unit_rate = _f(rate)
        _save_row(row, _f(row.quantity) + qty)
    else:
        need = -qty
        have = sum(_f(r.quantity) for r in rows)
        if need > have + 1e-9:
            raise StockError(f"{name or code}: asked {need:g}, only {have:g} in stock.")
        ordered = sorted(rows, key=lambda r: 0 if (wid and r.warehouse_id.lower() == wid.lower()) else 1)
        for r in ordered:
            if need <= 1e-9:
                break
            take = min(need, _f(r.quantity))
            if take > 0:
                _save_row(r, _f(r.quantity) - take)
                need -= take
    closing = total_for(code)
    unit = _f(rate) or next((_f(r.unit_rate) for r in rows if _f(r.unit_rate)), 0.0)
    StockLedgerEntry.objects.create(
        id=(ledger_id or f"ledg-{uuid.uuid4().hex[:20]}")[:64],
        date=str(date or datetime.now().strftime('%Y-%m-%d')), transaction_type=txn_type, reference_number=str(reference or '')[:64],
        item_id=(item.id if item else (rows[0].item_id if rows else code)), item_code=code, item_name=name,
        warehouse_id=wid or (rows[0].warehouse_id if rows else 'WH-001'),
        inward_quantity=qty if qty > 0 else 0, outward_quantity=-qty if qty < 0 else 0, closing_quantity=closing,
        unit_rate=unit, total_amount=abs(qty) * unit, performed_by=str(by or '')[:150])
    from .packing import track
    track(code, _f(qty), txn_type, sealed=sealed)
    return closing


def already_posted(reference, code, txn_types):
    return StockLedgerEntry.objects.filter(reference_number=reference, item_code__iexact=code, transaction_type__in=txn_types).exists()


def check_outward(lines, qty_keys):
    """Messages for lines that would take more than is in stock (or name an item that has no stock at all)."""
    need, names = {}, {}
    for ln in lines or []:
        if not isinstance(ln, dict):
            continue
        q = _f(line_value(ln, *qty_keys))
        if q <= 0:
            continue
        code, name, _ = resolve_code(ln)
        if not code:
            continue
        need[code.lower()] = need.get(code.lower(), 0) + q
        names[code.lower()] = (code, name)
    out = []
    for key, q in need.items():
        code, name = names[key]
        have = total_for(code)
        if q > have + 1e-9:
            out.append(f"{name or code} ({code}): asked {q:g}, in stock {have:g}")
    return out


def net_moves(reference, types=None):
    """{(code, warehouse): (net qty, name)} of the ledger lines of one document (optionally only some types)."""
    qs = StockLedgerEntry.objects.filter(reference_number=reference)
    if types:
        qs = qs.filter(transaction_type__in=types)
    out = {}
    for e in qs:
        key = (e.item_code, e.warehouse_id)
        net, _ = out.get(key, (0.0, e.item_name))
        out[key] = (net + _f(e.inward_quantity) - _f(e.outward_quantity), e.item_name)
    return out


@transaction.atomic
def undo(reference, label, by='', types=None, sign=-1):
    """Cancel (sign=-1) what a document did to stock, or put it back (sign=+1, only the given types) on restore.
    Additions are done before removals, so a cancel never fails half-way on a temporary shortage."""
    moves = [(code, wh, sign * net, name) for (code, wh), (net, name) in net_moves(reference, types).items() if abs(net) > 1e-9]
    for code, wh, qty, name in sorted(moves, key=lambda m: -m[2]):
        move(code, qty, label, reference, warehouse_id=wh, name=name, by=by)
