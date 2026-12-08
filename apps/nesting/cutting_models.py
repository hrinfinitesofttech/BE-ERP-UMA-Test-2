"""
Nesting & Cutting department: internal project cutting and external (outside customer) job work.

    CuttingJob -> CuttingPart (what to cut)
              -> MaterialIssue (sheets taken from the Nesting Store) -> remnants / scrap back
              -> CuttingEntry (daily progress)
              -> Dispatch (hand-over to Production, or delivery to the customer)
              -> CuttingLog (every action, including the approval history)
    CuttingSheet is the Nesting Store: one lot of identical sheets, or one single remnant.
"""
from django.db import models
from django.utils import timezone

DENSITY_KG_M3 = {'MS': 7850, 'SS': 8000, 'Aluminium': 2700, 'GI': 7850, 'Copper': 8960, 'Brass': 8500, 'Other': 7850}


def sheet_weight(material, thickness_mm, area_m2):
    return round(area_m2 * (thickness_mm / 1000) * DENSITY_KG_M3.get(material, 7850), 3)


def number(model, prefix, field='number'):
    head = f'{prefix}-{timezone.now().year}-'
    n = model.objects.filter(**{f'{field}__startswith': head}).count() + 1
    while model.objects.filter(**{field: f'{head}{n:04d}'}).exists():
        n += 1
    return f'{head}{n:04d}'


class CuttingSettings(models.Model):
    """Who may approve cutting jobs, besides admins."""
    approver_ids = models.JSONField(default=list, blank=True)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class CuttingJob(models.Model):
    TYPES = [('internal', 'Internal project'), ('external', 'External job work')]

    number = models.CharField(max_length=30, unique=True, blank=True)
    order_number = models.CharField(max_length=30, blank=True, default='')       # Cutting Job Order, given on approval
    job_type = models.CharField(max_length=10, choices=TYPES)
    # draft, pending, revision, rejected, approved, cutting, hold, cut, closed, cancelled
    status = models.CharField(max_length=10, default='draft')
    priority = models.CharField(max_length=10, default='normal')

    project_id = models.CharField(max_length=64, blank=True, default='')
    project_number = models.CharField(max_length=64, blank=True, default='')
    project_name = models.CharField(max_length=255, blank=True, default='')
    job_order_no = models.CharField(max_length=64, blank=True, default='')

    customer_id = models.CharField(max_length=64, blank=True, default='')
    customer_name = models.CharField(max_length=200, blank=True, default='')
    company_name = models.CharField(max_length=200, blank=True, default='')
    contact = models.CharField(max_length=60, blank=True, default='')
    email = models.CharField(max_length=120, blank=True, default='')
    address = models.TextField(blank=True, default='')
    gstin = models.CharField(max_length=20, blank=True, default='')
    material_ownership = models.CharField(max_length=10, default='company')     # company, customer
    rate_unit = models.CharField(max_length=10, default='pcs')                  # pcs, kg, job
    lumpsum = models.FloatField(default=0)
    gst_percent = models.FloatField(default=18)

    expected_date = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True, default='')

    layout_reference = models.CharField(max_length=150, blank=True, default='')
    layout_notes = models.TextField(blank=True, default='')
    planned_sheets = models.IntegerField(default=0)
    utilisation_percent = models.FloatField(default=0)
    machine = models.CharField(max_length=150, blank=True, default='')
    operator = models.CharField(max_length=150, blank=True, default='')

    created_by = models.CharField(max_length=150, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = number(CuttingJob, 'CJ-INT' if self.job_type == 'internal' else 'CJ-EXT')
        super().save(*args, **kwargs)

    @property
    def party(self):
        if self.job_type == 'internal':
            return ' '.join(x for x in (self.project_number, self.project_name) if x)
        return self.company_name or self.customer_name


class CuttingPart(models.Model):
    job = models.ForeignKey(CuttingJob, on_delete=models.CASCADE, related_name='parts')
    part_name = models.CharField(max_length=200)
    drawing_number = models.CharField(max_length=100, blank=True, default='')
    material_type = models.CharField(max_length=30, default='MS')
    grade = models.CharField(max_length=60, blank=True, default='')
    thickness_mm = models.FloatField()
    length_mm = models.FloatField(default=0)
    width_mm = models.FloatField(default=0)
    required_qty = models.IntegerField()
    rate = models.FloatField(default=0)

    class Meta:
        ordering = ['id']

    @property
    def unit_weight_kg(self):
        return sheet_weight(self.material_type, self.thickness_mm, self.length_mm * self.width_mm / 1_000_000)


class CuttingSheet(models.Model):
    """Nesting Store. `quantity` is what is on the rack now."""
    sheet_no = models.CharField(max_length=30, unique=True, blank=True)
    kind = models.CharField(max_length=10, default='full')      # full, partial, remnant
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='children')
    material_name = models.CharField(max_length=200, blank=True, default='')
    material_type = models.CharField(max_length=30, default='MS')
    grade = models.CharField(max_length=60, blank=True, default='')
    thickness_mm = models.FloatField()
    length_mm = models.FloatField(default=0)
    width_mm = models.FloatField(default=0)
    area_m2 = models.FloatField(default=0)                      # per piece
    unit_weight_kg = models.FloatField(default=0)               # per piece
    weight_is_actual = models.BooleanField(default=False)
    quantity = models.IntegerField(default=0)
    uom = models.CharField(max_length=5, default='PCS')
    ownership = models.CharField(max_length=10, default='company')
    customer_name = models.CharField(max_length=200, blank=True, default='')
    job = models.ForeignKey(CuttingJob, null=True, blank=True, on_delete=models.PROTECT, related_name='customer_sheets')
    location = models.CharField(max_length=100, blank=True, default='')
    rate_per_kg = models.FloatField(default=0)
    item_code = models.CharField(max_length=64, blank=True, default='')      # item master, when it came from the store
    created_by = models.CharField(max_length=150, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['material_type', 'thickness_mm', 'sheet_no']

    def save(self, *args, **kwargs):
        if not self.sheet_no:
            self.sheet_no = number(CuttingSheet, 'SH' if self.kind == 'full' else 'REM', 'sheet_no')
        if not self.area_m2:
            self.area_m2 = round(self.length_mm * self.width_mm / 1_000_000, 4)
        if not self.unit_weight_kg:
            self.unit_weight_kg = sheet_weight(self.material_type, self.thickness_mm, self.area_m2)
        super().save(*args, **kwargs)


class SheetMovement(models.Model):
    """Every change of Nesting Store stock."""
    sheet = models.ForeignKey(CuttingSheet, on_delete=models.CASCADE, related_name='movements')
    job = models.ForeignKey(CuttingJob, null=True, blank=True, on_delete=models.SET_NULL, related_name='movements')
    kind = models.CharField(max_length=20)      # opening, from_store, from_customer, issue, return, remnant, to_customer, adjust
    quantity = models.IntegerField()            # + in, - out
    weight_kg = models.FloatField(default=0)    # + in, - out
    by = models.CharField(max_length=150, blank=True, default='')
    at = models.DateTimeField(auto_now_add=True)
    remarks = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-at', '-id']


class MaterialRequest(models.Model):
    """Sheets the Nesting Store does not have, asked from the Main or Production Store."""
    number = models.CharField(max_length=30, unique=True, blank=True)
    job = models.ForeignKey(CuttingJob, on_delete=models.CASCADE, related_name='material_requests')
    from_store = models.CharField(max_length=20, default='Main Store')
    material_type = models.CharField(max_length=30, default='MS')
    thickness_mm = models.FloatField()
    size = models.CharField(max_length=60, blank=True, default='')
    quantity = models.IntegerField()
    remarks = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(max_length=10, default='open')        # open, done, cancelled
    requested_by = models.CharField(max_length=150, blank=True, default='')
    requested_at = models.DateTimeField(auto_now_add=True)
    closed_by = models.CharField(max_length=150, blank=True, default='')
    sheet = models.ForeignKey(CuttingSheet, null=True, blank=True, on_delete=models.SET_NULL, related_name='requests')

    class Meta:
        ordering = ['-requested_at', '-id']

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = number(MaterialRequest, 'NMR')
        super().save(*args, **kwargs)


class MaterialIssue(models.Model):
    number = models.CharField(max_length=30, unique=True, blank=True)
    job = models.ForeignKey(CuttingJob, on_delete=models.PROTECT, related_name='issues')
    sheet = models.ForeignKey(CuttingSheet, on_delete=models.PROTECT, related_name='issues')
    quantity = models.IntegerField()
    weight_kg = models.FloatField()
    returned_qty = models.IntegerField(default=0)           # untouched sheets put back
    returned_kg = models.FloatField(default=0)              # untouched sheets + reusable remnants
    scrap_kg = models.FloatField(default=0)
    loss_kg = models.FloatField(default=0)
    settled = models.BooleanField(default=False)            # material reconciliation done
    date = models.DateField(default=timezone.localdate)
    issued_by = models.CharField(max_length=150, blank=True, default='')
    settled_by = models.CharField(max_length=150, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = number(MaterialIssue, 'MI')
        super().save(*args, **kwargs)

    @property
    def balance_kg(self):
        """Not yet accounted for; once settled this is the material that went into parts."""
        return round(max(0.0, self.weight_kg - self.returned_kg - self.scrap_kg - self.loss_kg), 3)


class NestingScrap(models.Model):
    job = models.ForeignKey(CuttingJob, on_delete=models.PROTECT, related_name='scraps')
    issue = models.ForeignKey(MaterialIssue, on_delete=models.CASCADE, related_name='scraps')
    material_type = models.CharField(max_length=30)
    grade = models.CharField(max_length=60, blank=True, default='')
    thickness_mm = models.FloatField()
    weight_kg = models.FloatField()
    ownership = models.CharField(max_length=10, default='company')
    status = models.CharField(max_length=10, default='in_yard')     # in_yard, sold, returned, disposed
    amount = models.FloatField(default=0)
    disposed_note = models.CharField(max_length=255, blank=True, default='')
    disposed_by = models.CharField(max_length=150, blank=True, default='')
    date = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ['-date', '-id']


class CuttingEntry(models.Model):
    """One day's cutting of one part."""
    job = models.ForeignKey(CuttingJob, on_delete=models.CASCADE, related_name='entries')
    part = models.ForeignKey(CuttingPart, on_delete=models.PROTECT, related_name='entries')
    date = models.DateField()
    good_qty = models.IntegerField(default=0)
    rejected_qty = models.IntegerField(default=0)
    machine = models.CharField(max_length=150, blank=True, default='')
    operator = models.CharField(max_length=150, blank=True, default='')
    material_used = models.CharField(max_length=200, blank=True, default='')
    remarks = models.CharField(max_length=255, blank=True, default='')
    by = models.CharField(max_length=150, blank=True, default='')
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-id']


class Dispatch(models.Model):
    """Cut parts leaving Nesting: a hand-over to Production, or a delivery challan to the customer."""
    number = models.CharField(max_length=30, unique=True, blank=True)
    job = models.ForeignKey(CuttingJob, on_delete=models.PROTECT, related_name='dispatches')
    kind = models.CharField(max_length=10)                  # handover, delivery
    date = models.DateField()
    lines = models.JSONField(default=list)                  # [{part_id, qty, received}]
    material_returned = models.JSONField(default=list)      # customer's own sheets sent back
    status = models.CharField(max_length=10, default='sent')        # sent, received
    vehicle_no = models.CharField(max_length=40, blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    issued_by = models.CharField(max_length=150, blank=True, default='')
    received_by = models.CharField(max_length=150, blank=True, default='')
    received_at = models.DateTimeField(null=True, blank=True)
    invoice_id = models.CharField(max_length=64, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = number(Dispatch, 'NHO' if self.kind == 'handover' else 'NDC')
        super().save(*args, **kwargs)


class CuttingLog(models.Model):
    job = models.ForeignKey(CuttingJob, on_delete=models.CASCADE, related_name='logs')
    action = models.CharField(max_length=20)
    remarks = models.TextField(blank=True, default='')
    by = models.CharField(max_length=150, blank=True, default='')
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['at', 'id']


class CuttingFile(models.Model):
    """Drawing / DXF / photo kept with a job or a remnant (small files, stored in the database)."""
    job = models.ForeignKey(CuttingJob, null=True, blank=True, on_delete=models.CASCADE, related_name='files')
    sheet = models.ForeignKey(CuttingSheet, null=True, blank=True, on_delete=models.CASCADE, related_name='files')
    name = models.CharField(max_length=200)
    data = models.TextField()       # data: URL
    by = models.CharField(max_length=150, blank=True, default='')
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['at', 'id']
