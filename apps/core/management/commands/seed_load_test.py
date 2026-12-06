"""
Load-test data: puts N (default 800) records into every business table of the ERP, so every list page has
hundreds of rows and the load on the server and the browser can be measured.

    python manage.py seed_load_test                 # 800 rows per table
    python manage.py seed_load_test --count 1000
    python manage.py seed_load_test --delete        # removes ALL load-test rows again (and their postings)

Every row it makes is marked: its id / number / code starts with "LT-" (users: username "lt_emp_...").
That mark is what --delete uses, so real records are never touched.

Before writing anything a copy of the database file is made next to it (db_before_loadtest_<time>.sqlite3).

Rows are written with bulk_create (fast), so save() side effects do not run. What the screens need from those
side effects is done here explicitly:
  * opening stock of the load-test items goes through the stock engine (balance + stock ledger),
  * load-test sales / purchase invoices, receipts, payments, expenses, journals, notes and vouchers are posted to
    the ledgers with the normal posting functions.
"""
import random
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.apps import apps
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand
from django.db import connection, models, transaction
from django.utils import timezone

TAG = 'LT-'
OUR_APPS = ['organization', 'authentication', 'core', 'crm', 'designer', 'projects', 'purchase', 'store',
            'production', 'nesting', 'accounting', 'hr', 'maintenance', 'integration']

# never filled: system / configuration / derived tables (derived ones are filled through the engines below)
SKIP = {
    'core.CompanySetting', 'core.NumberingSetting', 'core.Notification', 'core.RecordVersion',
    'core.FieldAuditHistory', 'core.BackupRecord', 'core.SecurityCheckRecord', 'core.GoLiveChecklistItem',
    'core.DataImportLog',
    'organization.Department', 'organization.Role',
    'accounting.FinancialYear', 'accounting.ChartOfAccount', 'accounting.TaxMaster', 'accounting.AccountGroup',
    'accounting.Ledger', 'accounting.LedgerEntry', 'accounting.AccountingPolicy', 'accounting.IntegrationSetting',
    'accounting.PartnershipDeed', 'accounting.Partner', 'accounting.PartnerTransaction', 'accounting.ProfitDistribution',
    'accounting.JobCostStatus', 'accounting.StockItem',
    'store.StockBalance', 'store.StockLedgerEntry', 'store.StockReservation', 'store.ItemCategory', 'store.UOMMaster',
    'store.Warehouse', 'store.WarehouseLocation',
    'hr.PayrollSettings', 'hr.PunchMachineConfig', 'hr.LeaveBalance', 'hr.SalaryComponent',
    'projects.ProjectPlanningRecordStore',
}
# master / log tables that --include-masters fills too. Financial years, taxes, roles, numbering, company settings and
# punch machine configs stay out on purpose: thousands of fake rows there would disturb billing, access and device sync.
MASTERS = {
    'core.Notification', 'core.RecordVersion', 'core.FieldAuditHistory', 'core.BackupRecord', 'core.SecurityCheckRecord',
    'core.GoLiveChecklistItem', 'core.DataImportLog', 'organization.Department', 'accounting.ChartOfAccount',
    'accounting.AccountGroup', 'accounting.StockItem', 'store.ItemCategory', 'store.UOMMaster', 'store.Warehouse',
    'store.WarehouseLocation', 'store.StockReservation', 'hr.LeaveBalance', 'hr.SalaryComponent', 'hr.LeaveType',
}
# filled first, in this order, because other tables point at them
FIRST = ['crm.Customer', 'purchase.Supplier', 'store.ItemMaster', 'authentication.User', 'projects.ProjectJobMaster',
         'crm.SalesOrder', 'purchase.PurchaseOrder', 'store.GoodsReceiptNote', 'designer.DesignJob',
         'production.WorkerMaster', 'production.WorkCenter']

CITIES = [('Vadodara', 'Gujarat', '390010'), ('Ahmedabad', 'Gujarat', '380015'), ('Surat', 'Gujarat', '395007'),
          ('Rajkot', 'Gujarat', '360002'), ('Pune', 'Maharashtra', '411001'), ('Mumbai', 'Maharashtra', '400072'),
          ('Indore', 'Madhya Pradesh', '452001'), ('Jaipur', 'Rajasthan', '302001')]
COMPANY_WORDS = ['Shree', 'Om', 'Sai', 'Krishna', 'Ambica', 'Jay', 'Patel', 'Shah', 'Mahavir', 'Navkar', 'Siddhi', 'Ganesh']
COMPANY_KIND = ['Foods', 'Dairy', 'Pharma', 'Chemicals', 'Agro', 'Engineering', 'Industries', 'Beverages', 'Spices', 'Snacks']
PRODUCTS = ['Batch Fryer', 'Continuous Fryer', 'Roaster', 'Seasoning Drum', 'Conveyor Belt', 'Bucket Elevator',
            'Vibro Sifter', 'Mixing Tank', 'Storage Silo', 'Pulverizer', 'Blancher', 'Dryer', 'Cooling Tunnel']
MATERIALS = ['SS304 Sheet', 'SS316 Sheet', 'MS Plate', 'SS Pipe', 'MS Angle', 'Bearing', 'Gear Motor', 'VFD Drive',
             'SS Bolt', 'Gasket', 'Chain Sprocket', 'Burner', 'Thermocouple', 'Control Panel', 'SS Round Bar']
FIRST_NAMES = ['Amit', 'Rahul', 'Kiran', 'Nilesh', 'Hardik', 'Jignesh', 'Priya', 'Neha', 'Komal', 'Ravi', 'Vipul', 'Bhavesh',
               'Mehul', 'Sanjay', 'Dhruv', 'Pooja', 'Hetal', 'Paresh', 'Ketan', 'Manish']
LAST_NAMES = ['Patel', 'Shah', 'Desai', 'Mehta', 'Joshi', 'Parmar', 'Rathod', 'Trivedi', 'Solanki', 'Chauhan']
# low-variety text columns: the values already used in the database are reused, so filters / badges look real
SAMPLE = ('status', 'priority', 'type', 'category', 'stage', 'mode', 'kind', 'level', 'health', 'condition', 'source',
          'method', 'frequency', 'gender', 'unit', 'uom', 'department', 'designation', 'industry', 'shift', 'month',
          'severity', 'result', 'decision', 'grade', 'segment', 'module', 'role', 'currency', 'nature', 'basis', 'period',
          'place_of_supply', 'reason', 'action', 'channel', 'state')
MONEY = ('amount', 'total', 'value', 'price', 'cost', 'salary', 'balance', 'limit', 'budget', 'rate', 'pay', 'gross',
         'net', 'basic', 'allowance', 'deduction', 'fee', 'charge', 'revenue', 'profit', 'expense', 'taxable', 'paid',
         'outstanding', 'emi', 'principal', 'interest', 'ctc', 'advance', 'loan')


# tables whose real records also start with LT- (leave types: LT-CL, LT-SL ...) need a longer mark
MARKS = {'hr.LeaveType': 'LT-LT-'}


def snake(name):
    out = ''
    for i, ch in enumerate(name):
        if ch.isupper() and i and not name[i - 1].isupper():
            out += '_'
        out += ch.lower()
    return out


def abbr(model):
    caps = ''.join(c for c in model.__name__ if c.isupper())
    return (caps if len(caps) >= 2 else model.__name__[:4]).upper()


def is_tag_field(f):
    return isinstance(f, models.CharField) and (f.primary_key or f.unique)


def tag_field(model):
    """The column that carries the LT- mark of a row."""
    pk = model._meta.pk
    if isinstance(pk, models.CharField):
        return pk.name
    for f in model._meta.concrete_fields:
        if isinstance(f, models.CharField) and f.unique:
            return f.name
    for f in model._meta.concrete_fields:   # no unique text column: the first plain text column carries the mark
        if isinstance(f, models.CharField) and not f.choices and (f.max_length or 0) >= 12 and not f.null:
            return f.name
    return None


class Seeder:
    def __init__(self, n, out, masters=False):
        self.n, self.out = n, out
        self.skip = SKIP - MASTERS if masters else SKIP
        self.rng = random.Random(800)
        self.today = date.today()
        self.made = {}        # label -> list of created objects
        self.by_snake = {}    # 'sales_order' -> model label (for X_id / X_number lookups)
        self.samples = {}
        self.deadline = None
        self.unfinished = False

    # ------------------------------------------------------------------ helpers
    def pick(self, label, i):
        rows = self.made.get(label) or []
        return rows[(i * 7 + 3) % len(rows)] if rows else None

    def day(self, i, spread=365):
        return self.today - timedelta(days=(i * 37) % spread)

    def sample(self, model, f):
        key = (model._meta.label, f.name)
        if key not in self.samples:
            vals = []
            try:
                qs = model._default_manager.exclude(**{f.name: ''}).exclude(**{f.name + '__isnull': True})
                vals = [v for v in qs.values_list(f.name, flat=True).distinct()[:25]
                        if isinstance(v, str) and not v.startswith(TAG) and len(v) <= (f.max_length or 999)]
            except Exception:
                vals = []
            self.samples[key] = vals
        return self.samples[key]

    def person(self, i):
        return f'{FIRST_NAMES[i % len(FIRST_NAMES)]} {LAST_NAMES[(i // len(FIRST_NAMES)) % len(LAST_NAMES)]}'

    def company(self, i):
        return f'{COMPANY_WORDS[i % len(COMPANY_WORDS)]} {COMPANY_KIND[(i // 3) % len(COMPANY_KIND)]} LT-{i + 1:04d}'

    def line_items(self, i, ctx):
        lines = []
        for k in range(3):
            it = self.pick('store.ItemMaster', i + k * 11)
            code = getattr(it, 'item_code', f'LT-ITM-{k}') if it else f'LT-ITM-{k}'
            name = getattr(it, 'item_name', MATERIALS[k]) if it else MATERIALS[(i + k) % len(MATERIALS)]
            qty = (i + k) % 20 + 1
            rate = float(((i * 13 + k * 101) % 900) + 100)
            amt = round(qty * rate, 2)
            tax = round(amt * 0.18, 2)
            lines.append({
                'id': f'LT-L{i + 1}-{k + 1}', 'sr_no': k + 1, 'item_id': getattr(it, 'id', ''), 'item_code': code,
                'item_name': name, 'material_name': name, 'particulars': name, 'description': name,
                'quantity': qty, 'required_quantity': qty, 'ordered_quantity': qty, 'received_quantity': qty,
                'accepted_quantity': qty, 'issued_quantity': qty, 'unit': 'Nos', 'uom': 'Nos', 'unit_of_measure': 'Nos',
                'rate': rate, 'unit_price': rate, 'amount': amt, 'total_price': amt, 'taxable_value': amt,
                'total_amount': round(amt + tax, 2), 'net_amount': round(amt + tax, 2),
                'tax_rate': 18, 'tax_percent': 18, 'gst_percentage': 18, 'tax_amount': tax, 'hsn_sac': '8438', 'hsn_code': '8438',
            })
        return lines

    def journal_lines(self, i):
        amt = float(((i * 97) % 40000) + 1000)
        return [{'id': f'LT-J{i + 1}-1', 'ledger_name': 'Mics. Exp.', 'account_name': 'Mics. Exp.', 'debit': amt, 'credit': 0,
                 'narration': 'Journal entry'},
                {'id': f'LT-J{i + 1}-2', 'ledger_name': 'Cash', 'account_name': 'Cash', 'debit': 0, 'credit': amt,
                 'narration': 'Journal entry'}]

    # ------------------------------------------------------------------ one value for one column
    def value(self, model, f, i, ctx):
        name = f.name.lower()
        label = model._meta.label
        if f.primary_key and isinstance(f, models.CharField):
            return f'{TAG}{abbr(model)}-{i + 1:05d}'[:f.max_length]
        if f.choices:
            opts = [c[0] for c in f.flatchoices]
            return opts[i % len(opts)] if opts else f.get_default()

        if isinstance(f, models.JSONField):
            if name in ('items', 'lines') and label in ('accounting.JournalEntry', 'accounting.Voucher'):
                return self.journal_lines(i)
            if name in ('items', 'lines', 'parts_used', 'spare_parts_used', 'required_parts', 'required_spare_parts',
                        'covered_items', 'boxes'):
                return self.line_items(i, ctx)
            return f.get_default()

        if isinstance(f, models.BooleanField):
            return True if name == 'is_active' else f.get_default()

        if isinstance(f, (models.DateTimeField,)):
            if f.auto_now or f.auto_now_add:
                return None
            return timezone.make_aware(datetime.combine(self.day(i), datetime.min.time()).replace(hour=10)) if not f.null or i % 3 else None
        if isinstance(f, models.DateField):
            if 'due' in name or 'end' in name or 'target' in name or 'expiry' in name or 'valid' in name:
                return self.day(i) + timedelta(days=30)
            return self.day(i)

        if isinstance(f, (models.IntegerField, models.FloatField, models.DecimalField)) and not isinstance(f, models.AutoField):
            if 'tds' in name or 'round_off' in name or 'discount' in name:
                v = 0
            elif 'year' in name:
                v = self.today.year
            elif 'month' in name:
                v = i % 12 + 1
            elif 'percent' in name or 'progress' in name or 'score' in name or 'efficiency' in name:
                v = (i * 7) % 101
            elif 'gst' in name or 'tax_rate' in name:
                v = 18
            elif any(m in name for m in MONEY):
                v = ((i * 7919) % 250000) + 1000
            elif 'qty' in name or 'quantity' in name or 'stock' in name or 'count' in name:
                v = (i % 50) + 1
            elif 'day' in name:
                v = i % 30 + 1
            elif 'hour' in name:
                v = i % 9
            else:
                v = i % 10 + 1
            if isinstance(f, models.DecimalField):
                cap = 10 ** (f.max_digits - f.decimal_places) - 1
                return Decimal(min(v, cap)).quantize(Decimal(1).scaleb(-f.decimal_places))
            if isinstance(f, models.SmallIntegerField) or isinstance(f, models.PositiveSmallIntegerField):
                return min(v, 30000)
            return v

        if not isinstance(f, (models.CharField, models.TextField)):
            return f.get_default() if f.has_default() else None

        ml = getattr(f, 'max_length', None) or 4000
        cut = lambda s: s if s is None else str(s)[:ml]

        # links to other records: X_id / X_name / X_number / X_code
        for prefix, key in (('customer', 'customer'), ('client', 'customer'), ('supplier', 'supplier'), ('vendor', 'supplier'),
                            ('project', 'project'), ('job', 'project'), ('item', 'item'), ('material', 'item'),
                            ('employee', 'employee'), ('worker', 'employee'), ('assigned', 'employee'), ('engineer', 'employee'),
                            ('technician', 'employee'), ('manager', 'employee'), ('requested_by', 'employee'),
                            ('approved_by', 'employee'), ('created_by', 'employee'), ('prepared_by', 'employee'),
                            ('issued_to', 'employee'), ('received_by', 'employee'), ('returned_by', 'employee'),
                            ('designer', 'employee'), ('owner', 'employee'), ('sales_person', 'employee'),
                            ('reporting', 'employee'), ('warehouse', 'warehouse')):
            if not name.startswith(prefix) and not name.endswith(prefix) and prefix not in name:
                continue
            obj = ctx.get(key)
            if obj is None or (label == 'store.Warehouse' and key == 'warehouse'):
                break
            if key == 'project' and name.startswith('job') and name.endswith('_id') and 'project_id' not in name:
                return cut(obj['id'])
            if name.endswith('_id') or name in (prefix,) and key in ('customer', 'supplier', 'project'):
                return cut(obj['id'])
            if name.endswith('_code') or name.endswith('_number') or name.endswith('_no'):
                if key == 'project':
                    return cut(obj['job'] if 'job' in name else obj['number'])
                return cut(obj['code'])
            if 'name' in name or name in ('requested_by', 'approved_by', 'created_by', 'prepared_by', 'issued_to',
                                          'received_by', 'returned_by', 'designer', 'owner', 'assigned_to',
                                          'assigned_sales_person', 'project_manager', 'technician', 'engineer'):
                return cut(obj['name'])
            if 'gstin' in name and 'gstin' in obj:
                return cut(obj['gstin'])
            break

        if name.endswith('_id'):
            other = self.by_snake.get(name[:-3])
            row = self.pick(other, i) if other else None
            return cut(row.pk if row is not None else '')
        if (name.endswith('_number') or name.endswith('_no') or name.endswith('_code')) and not f.unique:
            other = self.by_snake.get(name.rsplit('_', 1)[0])
            if other:
                row = self.pick(other, i)
                num = getattr(row, tag_field(apps.get_model(other)) or 'pk', '') if row is not None else ''
                return cut(num)
        if f.unique or name.endswith('_number') or name.endswith('_no') or name.endswith('_code') or name in ('code', 'number'):
            return cut(f'{TAG}{abbr(model)}-{i + 1:05d}')

        city, state, pin = CITIES[i % len(CITIES)]
        if 'email' in name:
            return cut(f'lt{i + 1}@example.com')
        if any(k in name for k in ('mobile', 'phone', 'whatsapp', 'contact_no', 'contact_number')):
            return cut(f'98{(i * 7919) % 100000000:08d}')
        if 'gstin' in name:
            return cut(f'24AAACL{i % 10000:04d}F1Z5')
        if name == 'pan' or name.endswith('_pan'):
            return cut(f'AAACL{i % 10000:04d}F')
        if 'ifsc' in name:
            return 'HDFC0001234'
        if 'pincode' in name or name.endswith('pin'):
            return pin
        if name == 'city' or name.endswith('_city'):
            return city
        if name == 'state' or name.endswith('_state'):
            return state
        if name == 'country':
            return 'India'
        if 'address' in name or 'location' in name:
            return cut(f'Plot {i + 1}, GIDC Estate, {city}, {state} {pin}')
        if 'time' in name and 'date' not in name:
            return f'{9 + i % 8:02d}:{(i * 15) % 60:02d}'
        if 'date' in name or name.endswith('_on') or name.endswith('_at') or name in ('dob', 'joining'):
            d = self.day(i)
            if 'due' in name or 'target' in name or 'end' in name or 'expiry' in name or 'delivery' in name:
                d = d + timedelta(days=30)
            return d.isoformat() if not name.endswith('_at') else f'{d.isoformat()}T10:00:00'
        if any(s in name for s in SAMPLE) and f.max_length and f.max_length <= 120:
            vals = self.sample(model, f)
            if vals:
                return vals[i % len(vals)]
            if f.has_default() and f.get_default() not in (None, ''):
                return f.get_default()
        if name in ('website', 'url', 'link') or name.endswith('_url'):
            return ''
        if name in ('product_name', 'product', 'equipment_name', 'machine_name', 'asset_name', 'machine'):
            return cut(ctx['product'])
        if 'name' in name or name in ('title', 'subject'):
            return cut(f'{ctx["product"]} {model._meta.verbose_name.title()} {i + 1}')
        if isinstance(f, models.TextField) or name in ('description', 'remarks', 'notes', 'narration', 'specification',
                                                        'comments', 'details', 'summary'):
            return f'{ctx["product"]} - supply as per approved specification.'
        if f.has_default() and f.get_default() not in (None, ''):
            return f.get_default()
        if f.blank:
            return ''
        return cut(f'{TAG}{i + 1}')

    def ctx(self, i):
        c = self.pick('crm.Customer', i)
        s = self.pick('purchase.Supplier', i)
        p = self.pick('projects.ProjectJobMaster', i)
        it = self.pick('store.ItemMaster', i)
        e = self.pick('authentication.User', i)
        w = self.warehouses[i % len(self.warehouses)] if self.warehouses else None
        return {
            'product': PRODUCTS[i % len(PRODUCTS)],
            'customer': c and {'id': c.pk, 'code': c.customer_code, 'name': c.company_name, 'gstin': c.gstin},
            'supplier': s and {'id': s.pk, 'code': getattr(s, 'supplier_code', s.pk), 'name': getattr(s, 'supplier_name', '') or getattr(s, 'company_name', ''), 'gstin': getattr(s, 'gstin', '')},
            'project': p and {'id': p.pk, 'number': p.project_number, 'job': p.job_number, 'code': p.project_number, 'name': p.product_name},
            'item': it and {'id': it.pk, 'code': it.item_code, 'name': it.item_name},
            'employee': e and {'id': e.pk, 'code': e.username, 'name': f'{e.first_name} {e.last_name}'.strip() or e.username},
            'warehouse': w and {'id': w.pk, 'code': getattr(w, 'code', w.pk), 'name': getattr(w, 'name', '')},
        }

    # ------------------------------------------------------------------ fixes so totals / names look like real records
    def polish(self, model, obj, i, ctx):
        label = model._meta.label
        if label == 'crm.Customer':
            obj.company_name = self.company(i)
            obj.contact_person = self.person(i)
        elif label == 'purchase.Supplier':
            for fname in ('supplier_name', 'company_name', 'name'):
                if hasattr(obj, fname):
                    setattr(obj, fname, f'{MATERIALS[i % len(MATERIALS)].split()[0]} Traders LT-{i + 1:04d}')
            if hasattr(obj, 'contact_person'):
                obj.contact_person = self.person(i + 3)
        elif label == 'store.ItemMaster':
            obj.item_name = f'{MATERIALS[i % len(MATERIALS)]} LT-{i + 1:04d}'
        elif label == 'projects.ProjectJobMaster':
            obj.project_number = f'LT-PRJ-{i + 1:05d}'
            obj.job_number = f'LT-JOB-{i + 1:05d}'
            obj.product_name = f'{PRODUCTS[i % len(PRODUCTS)]} {200 + (i % 8) * 100} kg/hr'
        elif label == 'authentication.User':
            fn, ln = FIRST_NAMES[i % len(FIRST_NAMES)], LAST_NAMES[(i // len(FIRST_NAMES)) % len(LAST_NAMES)]
            obj.username = f'lt_emp_{i + 1:04d}'
            obj.first_name, obj.last_name = fn, ln
            obj.email = f'lt_emp_{i + 1}@example.com'
            obj.password = self.unusable
            obj.is_superuser = obj.is_staff = False
            obj.is_active = True
            if hasattr(obj, 'employee_code'):
                obj.employee_code = f'LT-EMP-{i + 1:04d}'
            if hasattr(obj, 'role_type'):
                obj.role_type = 'employee' if 'employee' in [c[0] for c in model._meta.get_field('role_type').flatchoices] else obj.role_type
            for fname in ('assigned_modules', 'explicit_restrictions'):
                setattr(obj, fname, [])
            obj.custom_permissions = {}
            obj.force_password_change = False

        # line totals -> header totals
        items = getattr(obj, 'items', None)
        if isinstance(items, list) and items and 'amount' in items[0]:
            taxable = Decimal(str(round(sum(x['amount'] for x in items), 2)))
            tax = (taxable * Decimal('0.18')).quantize(Decimal('0.01'))
            half = (tax / 2).quantize(Decimal('0.01'))
            grand = taxable + tax
            paid = Decimal(0) if i % 3 else grand
            vals = {'taxable_amount': taxable, 'subtotal': taxable, 'sub_total': taxable, 'total_amount': grand,
                    'cgst_amount': half, 'sgst_amount': tax - half, 'igst_amount': Decimal(0), 'cgst_total': half,
                    'sgst_total': tax - half, 'igst_total': Decimal(0), 'tax_total': tax, 'tax_amount': tax,
                    'total_tax': tax, 'grand_total': grand, 'net_amount': grand, 'total_value': grand, 'round_off': Decimal(0),
                    'discount_total': Decimal(0), 'paid_amount': paid, 'outstanding_amount': grand - paid,
                    'balance_amount': grand - paid}
            for k, v in vals.items():
                try:
                    f = model._meta.get_field(k)
                except Exception:
                    continue
                if isinstance(f, models.DecimalField):
                    setattr(obj, k, v)
                elif isinstance(f, (models.FloatField, models.IntegerField)):
                    setattr(obj, k, type(f.to_python(1))(v) if not isinstance(f, models.IntegerField) else int(v))
            if label in ('accounting.SalesInvoice', 'accounting.PurchaseInvoice'):
                obj.payment_status = 'Paid' if paid else 'Unpaid'
                obj.status = 'Posted' if 'Posted' in self.sample(model, model._meta.get_field('status')) else obj.status
        elif not isinstance(items, list) or not items:
            # documents without lines: tax and total follow from the taxable amount
            for base_f, tax_f, tot_f in (('taxable_amount', 'tax_amount', 'total_amount'), ('sub_total', 'tax_amount', 'grand_total'),
                                         ('taxable_value', 'tax_amount', 'total_amount'), ('subtotal', 'tax_amount', 'grand_total')):
                names = {f.name: f for f in model._meta.concrete_fields}
                if base_f in names and tax_f in names and tot_f in names and isinstance(names[base_f], models.DecimalField):
                    base = Decimal(getattr(obj, base_f) or 0)
                    tax = (base * Decimal('0.18')).quantize(Decimal('0.01'))
                    setattr(obj, tax_f, tax)
                    setattr(obj, tot_f, base + tax)
                    break
        lines = getattr(obj, 'lines', None)
        if label == 'accounting.JournalEntry' and isinstance(lines, list) and lines:
            obj.total_debit = obj.total_credit = Decimal(str(lines[0]['debit']))
        if label == 'accounting.Voucher' and isinstance(lines, list) and lines:
            obj.total_amount = Decimal(str(lines[0]['debit']))

    # ------------------------------------------------------------------ one table
    def fill(self, model):
        label = model._meta.label
        fields = [f for f in model._meta.concrete_fields if not isinstance(f, models.AutoField)]
        tf = tag_field(model)
        if tf is None:
            self.out(f'  skip {label}: no column to mark load-test rows')
            return 0
        mark = {'username__startswith': 'lt_emp_'} if label == 'authentication.User' else {f'{tf}__startswith': MARKS.get(label, TAG)}
        mark_all = mark
        have = model._default_manager.filter(**mark).count()
        if have >= self.n:
            self.made[label] = list(model._default_manager.filter(**mark))
            self.out(f'  {label}: load-test rows already there ({len(self.made[label])}), kept')
            return -len(self.made[label])
        rows = []
        for i in range(have, self.n):     # a table that already has some load-test rows is topped up to n
            ctx = self.ctx(i)
            obj = model()
            for f in fields:
                if isinstance(f, (models.ForeignKey, models.OneToOneField)):
                    rel = f.related_model
                    rl = rel._meta.label
                    target = self.pick(rl, i) if rl in self.made else None
                    if target is None:
                        target = rel._default_manager.order_by('?').first() if not f.null else None
                    if isinstance(f, models.OneToOneField) and target is not None and rl not in self.made:
                        target = None
                    if target is None and not f.null:
                        self.out(f'  skip {label}: needs a {rl} row')
                        return 0
                    setattr(obj, f.name, target)
                    continue
                v = self.value(model, f, i, ctx)
                if v is None and not f.null and (f.auto_now or f.auto_now_add):
                    continue
                if v is None and not f.null:
                    v = f.get_default() if f.has_default() else ('' if isinstance(f, (models.CharField, models.TextField)) else 0)
                setattr(obj, f.attname, v)
            # make the mark column carry LT- even when the heuristics gave it another value
            cur = getattr(obj, tf)
            if label != 'authentication.User' and not str(cur).startswith(TAG):
                tfield = model._meta.get_field(tf)
                mark = f'{TAG}{cur}' if (cur and not (tfield.unique or tfield.primary_key)) else f'{TAG}{abbr(model)}-{i + 1:05d}'
                setattr(obj, tf, mark[:tfield.max_length])
            self.polish(model, obj, i, ctx)
            rows.append(obj)
        # unique text columns: no value may repeat among the new rows or clash with a row already in the table
        for f in fields:
            if f.unique and isinstance(f, models.CharField) and not f.primary_key:
                mgr = getattr(model, 'all_objects', model._default_manager)
                seen = set(mgr.values_list(f.attname, flat=True))
                for i, o in enumerate(rows, have):
                    v = getattr(o, f.attname)
                    if v in seen or not v:
                        v = f'{TAG}{abbr(model)}{f.name[:3].upper()}-{i + 1:05d}'
                        if len(v) > f.max_length:
                            v = f'{TAG}{i + 1:05d}'[:f.max_length]
                        if label in MARKS and f.name == tf:
                            v = f'{MARKS[label]}{i + 1:05d}'
                        setattr(o, f.attname, v)
                    seen.add(v)
        model._default_manager.bulk_create(rows, batch_size=200)
        self.made[label] = list(model._default_manager.filter(**mark_all))     # old and new load-test rows
        return len(rows)

    # ------------------------------------------------------------------ the whole run
    def run(self):
        from apps.store.models import Warehouse
        self.warehouses = list(Warehouse.objects.all()[:5])
        self.unusable = make_password(None)
        all_models = [m for a in OUR_APPS for m in apps.get_app_config(a).get_models()
                      if not m._meta.proxy and m._meta.managed and m._meta.label not in self.skip]
        for m in all_models:
            self.by_snake.setdefault(snake(m.__name__), m._meta.label)
        self.by_snake.update({'po': 'purchase.PurchaseOrder', 'grn': 'store.GoodsReceiptNote', 'so': 'crm.SalesOrder',
                              'design_job': 'designer.DesignJob', 'bom': 'designer.BOMHeader', 'rfq': 'purchase.RequestForQuotation',
                              'sales_invoice': 'accounting.SalesInvoice', 'purchase_invoice': 'accounting.PurchaseInvoice',
                              'lead': 'crm.Lead', 'enquiry': 'crm.Enquiry', 'quotation': 'crm.Quotation',
                              'work_order': 'production.WorkOrder', 'production_order': 'production.ProductionOrder',
                              'material_issue': 'store.MaterialIssue', 'issue': 'store.MaterialIssue',
                              'requisition': 'purchase.PurchaseRequisition', 'pr': 'purchase.PurchaseRequisition'})
        order = [apps.get_model(l) for l in FIRST if apps.get_model(l) in all_models]
        order += [m for m in all_models if m not in order]
        total, report = 0, []
        for m in order:
            if self.deadline and datetime.now() > self.deadline:
                self.out('  time budget used up: run the command again to continue')
                self.unfinished = True
                break
            try:
                with transaction.atomic():
                    n = self.fill(m)
            except Exception as ex:
                n = 0
                self.out(f'  FAILED {m._meta.label}: {str(ex)[:200]}')
            total += max(n, 0)
            report.append((m._meta.label, n))
            if n > 0:
                self.out(f'  {m._meta.label}: {n}')
        return total, report


def opening_stock(seeder, out):
    from apps.store import stock
    items = seeder.made.get('store.ItemMaster') or []
    wh = seeder.warehouses[0] if seeder.warehouses else None
    n = 0
    from apps.store.models import StockLedgerEntry
    done = set(StockLedgerEntry.objects.filter(transaction_type='Opening Stock', item_code__startswith=TAG)
               .values_list('item_code', flat=True))
    for i, it in enumerate(items):
        if it.item_code in done:
            continue
        if seeder.deadline and datetime.now() > seeder.deadline:
            seeder.unfinished = True
            break
        try:
            with transaction.atomic():
                stock.move(it.item_code, (i % 40) * 5 + 20, 'Opening Stock', it.item_code,
                           warehouse_id=getattr(wh, 'id', '') if wh else '', warehouse_name=getattr(wh, 'name', '') if wh else '',
                           name=it.item_name, rate=float(getattr(it, 'standard_rate', 0) or 0) or 250.0,
                           date=seeder.today.isoformat(), by='System', item=it)
            n += 1
        except Exception as ex:
            out(f'  stock {it.item_code}: {ex}')
            if n == 0 and i > 5:
                break
    return n


def post_accounts(seeder, out):
    from apps.accounting import posting as P
    from apps.accounting.ledger_models import LedgerEntry
    pairs = [('accounting.SalesInvoice', P.post_sales_invoice), ('accounting.PurchaseInvoice', P.post_purchase_invoice),
             ('accounting.CustomerReceipt', P.post_customer_receipt), ('accounting.SupplierPayment', P.post_supplier_payment),
             ('accounting.ExpenseEntry', P.post_expense), ('accounting.JournalEntry', P.post_journal_entry),
             ('accounting.ContraVoucher', P.post_contra), ('accounting.CreditNote', P.post_credit_note),
             ('accounting.DebitNote', P.post_debit_note), ('accounting.Voucher', P.post_voucher)]
    done, errors = {}, []
    for label, fn in pairs:
        k = 0
        src = label.split('.')[1]
        posted = set(LedgerEntry.objects.filter(source_type=src).values_list('source_id', flat=True))
        for obj in seeder.made.get(label) or []:
            if str(obj.pk) in posted:
                k += 1
                continue
            if seeder.deadline and datetime.now() > seeder.deadline:
                seeder.unfinished = True
                break
            try:
                with transaction.atomic():
                    fn(obj)
                k += 1
            except Exception as ex:
                errors.append(f'{label} {obj.pk}: {ex}')
        done[label] = k
    for e in errors[:10]:
        out('  posting error: ' + e[:200])
    return done, len(errors)


def backup_db(out):
    path = str(settings.DATABASES['default']['NAME'])
    target = path.replace('.sqlite3', '') + f'_before_loadtest_{datetime.now():%Y%m%d_%H%M%S}.sqlite3'
    src, dst = sqlite3.connect(path), sqlite3.connect(target)
    with dst:
        src.backup(dst)
    src.close(); dst.close()
    out(f'backup: {target}')
    return target


def delete_all(out):
    from apps.accounting.ledger_models import LedgerEntry
    from apps.store.models import StockBalance, StockLedgerEntry
    total = 0
    labels = [m for a in OUR_APPS for m in apps.get_app_config(a).get_models() if not m._meta.proxy and m._meta.managed]
    from apps.accounting.ledger_models import Ledger
    with transaction.atomic():
        # postings and stock lines of load-test documents, party ledgers of load-test customers / suppliers
        k = LedgerEntry.objects.filter(models.Q(source_id__startswith=TAG) | models.Q(voucher_no__startswith=TAG)).delete()[0]
        out(f'  ledger entries: {k} removed')
        k = Ledger.objects.filter(name__contains=' LT-', entries__isnull=True).delete()[0]
        out(f'  party ledgers: {k} removed')
        made = r'^(%s) .+ [0-9]+$' % '|'.join(PRODUCTS)
        k = Ledger.objects.filter(name__regex=made, entries__isnull=True, is_system=False).delete()[0]
        out(f'  voucher ledgers: {k} removed')
        k = StockLedgerEntry.objects.filter(item_code__startswith=TAG).delete()[0]
        k2 = StockBalance.all_objects.filter(item_code__startswith=TAG).hard_delete()[0]
        out(f'  stock lines: {k}, stock balances: {k2} removed')
        for m in labels:
            label = m._meta.label
            tf = 'username' if label == 'authentication.User' else tag_field(m)
            if not tf or label in ('core.CompanySetting', 'core.NumberingSetting'):
                continue
            mgr = getattr(m, 'all_objects', m._default_manager)
            qs = mgr.filter(**{f'{tf}__startswith': 'lt_emp_' if label == 'authentication.User' else MARKS.get(label, TAG)})
            k = qs.count()
            if k:
                if hasattr(qs, 'hard_delete'):
                    qs.hard_delete()
                else:
                    qs.delete()
                out(f'  {label}: {k} removed')
                total += k
    return total


class Command(BaseCommand):
    help = 'Puts N load-test rows (marked LT-) into every business table, or removes them again with --delete.'

    def add_arguments(self, parser):
        parser.add_argument('--count', type=int, default=800)
        parser.add_argument('--delete', action='store_true')
        parser.add_argument('--include-masters', action='store_true', help='also fill master and log tables')
        parser.add_argument('--no-backup', action='store_true')
        parser.add_argument('--max-seconds', type=int, default=0, help='stop after about this many seconds (run again to go on)')

    def handle(self, *args, **o):
        out = self.stdout.write
        if connection.vendor == 'sqlite' and not o['no_backup']:
            backup_db(out)
        if o['delete']:
            out(f'removed {delete_all(out)} load-test rows')
            return
        t0 = datetime.now()
        s = Seeder(o['count'], out, o['include_masters'])
        if o['max_seconds']:
            s.deadline = t0 + timedelta(seconds=o['max_seconds'])
        total, report = s.run()
        if s.unfinished:
            out(f'UNFINISHED rows written this run: {total} ({(datetime.now() - t0).seconds}s)')
            return
        out(f'rows written: {total} in {len(report)} tables')
        out(f'opening stock lines: {opening_stock(s, out)}')
        done, errs = post_accounts(s, out)
        out(f'posted to ledgers: {done} (errors: {errs})')
        empty = [l for l, n in report if not n]
        if empty:
            out('tables left without load-test rows: ' + ', '.join(empty))
        if s.unfinished:
            out(f'UNFINISHED (stock / posting) after {(datetime.now() - t0).seconds}s')
            return
        out(f'ALL DONE finished in {(datetime.now() - t0).seconds}s')
