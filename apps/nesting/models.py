"""
Nesting & Plate Cutting.

    DesignPart    one part of a design job (its own drawing file), uploaded by Design, cut by Nesting
    NestingWork   a cutting work: planning (nesting, plate chosen) -> requested (waiting for approval)
                  -> accepted / rejected -> cutting -> done
    NestingSheet  the Nesting sheet store: one row per lot of identical sheets (or left-over pieces)
    SheetUse      sheets taken from the store for a work, and what came back
    StockMovement every change of store stock (the store history)
    WorkPart      the design parts cut in one work (one plate can carry many parts), with how many of each are cut
    CuttingRun    one plate on the machine: Start cutting -> End cutting (the cutting time)
"""
from django.db import models
from django.utils import timezone


def next_number(model, prefix, field='number'):
    head = f'{prefix}-{timezone.now().year}-'
    n = model.objects.filter(**{f'{field}__startswith': head}).count() + 1
    while model.objects.filter(**{field: f'{head}{n:04d}'}).exists():
        n += 1
    return f'{head}{n:04d}'


class NestingSheet(models.Model):
    sheet_no = models.CharField(max_length=30, unique=True, blank=True)
    material = models.CharField(max_length=60, default='MS')
    grade = models.CharField(max_length=60, blank=True, default='')
    thickness_mm = models.FloatField(default=0)
    length_mm = models.FloatField(default=0)
    width_mm = models.FloatField(default=0)
    quantity = models.IntegerField(default=0)          # sheets in the store right now
    is_offcut = models.BooleanField(default=False)     # a left-over piece
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='offcuts')
    location = models.CharField(max_length=100, blank=True, default='')
    remarks = models.CharField(max_length=255, blank=True, default='')
    # material the customer brought for their own job: blank = company stock. It is used only for that
    # customer's works, and before company stock of the same material and thickness.
    customer_name = models.CharField(max_length=200, blank=True, default='')
    project_id = models.CharField(max_length=64, blank=True, default='')
    created_by = models.CharField(max_length=150, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['material', 'thickness_mm', 'sheet_no']

    def save(self, *args, **kwargs):
        if not self.sheet_no:
            self.sheet_no = next_number(NestingSheet, 'LP' if self.is_offcut else 'SH', 'sheet_no')
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.sheet_no} {self.material} {self.thickness_mm}mm'


class NestingWork(models.Model):
    PLANNING = 'planning'
    REQUESTED, ACCEPTED, REJECTED, CUTTING, DONE, CANCELLED = 'requested', 'accepted', 'rejected', 'cutting', 'done', 'cancelled'

    number = models.CharField(max_length=30, unique=True, blank=True)
    project_type = models.CharField(max_length=10, default='internal')      # internal, external
    project_id = models.CharField(max_length=64, blank=True, default='')
    design_job_id = models.CharField(max_length=64, blank=True, default='')  # the uploaded design being cut
    design_part = models.ForeignKey('DesignPart', null=True, blank=True, on_delete=models.SET_NULL, related_name='works')
    project_name = models.CharField(max_length=255, blank=True, default='')
    customer_name = models.CharField(max_length=200, blank=True, default='')  # external work
    task_name = models.CharField(max_length=255)                              # what to cut (part / shape)
    quantity = models.IntegerField()
    material_note = models.CharField(max_length=255, blank=True, default='')
    required_date = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True, default='')
    status = models.CharField(max_length=12, default=PLANNING)
    done_qty = models.IntegerField(default=0)
    requested_by = models.CharField(max_length=150, blank=True, default='')
    requested_by_id = models.CharField(max_length=64, blank=True, default='')
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.CharField(max_length=150, blank=True, default='')
    decided_at = models.DateTimeField(null=True, blank=True)
    reject_reason = models.CharField(max_length=255, blank=True, default='')
    # the approver opened the drawings and images of the parts and found them right, before approving
    checked_by = models.CharField(max_length=150, blank=True, default='')
    checked_at = models.DateTimeField(null=True, blank=True)
    done_by = models.CharField(max_length=150, blank=True, default='')
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-requested_at', '-id']

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = next_number(NestingWork, 'NW')
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.number} {self.task_name}'


class SheetUse(models.Model):
    work = models.ForeignKey(NestingWork, on_delete=models.CASCADE, related_name='uses')
    sheet = models.ForeignKey(NestingSheet, on_delete=models.PROTECT, related_name='uses')
    quantity = models.IntegerField()
    returned_qty = models.IntegerField(default=0)      # whole sheets put back unused
    by = models.CharField(max_length=150, blank=True, default='')
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['at', 'id']


class WorkPart(models.Model):
    """One design part in a cutting work: many parts are nested on one plate and approved together."""
    work = models.ForeignKey(NestingWork, on_delete=models.CASCADE, related_name='lines')
    part = models.ForeignKey('DesignPart', on_delete=models.CASCADE, related_name='lines')
    quantity = models.IntegerField()                   # pieces of this part to cut in this work
    done_qty = models.IntegerField(default=0)

    class Meta:
        ordering = ['id']
        constraints = [models.UniqueConstraint(fields=['work', 'part'], name='one_line_per_part_in_work')]


class CuttingRun(models.Model):
    """A plate on the machine: the time from "Start cutting" to "End cutting"."""
    work = models.ForeignKey(NestingWork, on_delete=models.CASCADE, related_name='runs')
    plate = models.CharField(max_length=255, blank=True, default='')    # the sheet(s) out for the work at the start
    started_at = models.DateTimeField()
    started_by = models.CharField(max_length=150, blank=True, default='')
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.CharField(max_length=150, blank=True, default='')
    cut_qty = models.IntegerField(default=0)                            # pieces entered at the end

    class Meta:
        ordering = ['started_at', 'id']

    @property
    def seconds(self):
        from django.utils import timezone
        return int(((self.ended_at or timezone.now()) - self.started_at).total_seconds())


class StockMovement(models.Model):
    sheet = models.ForeignKey(NestingSheet, on_delete=models.CASCADE, related_name='movements')
    work = models.ForeignKey(NestingWork, null=True, blank=True, on_delete=models.SET_NULL, related_name='movements')
    kind = models.CharField(max_length=10)             # add, take, return, offcut, adjust, edit
    quantity = models.IntegerField()                   # + into the store, - out of it
    by = models.CharField(max_length=150, blank=True, default='')
    at = models.DateTimeField(auto_now_add=True)
    remarks = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-at', '-id']


class DesignPart(models.Model):
    """
    One part of a machine, with its own drawing. Design uploads parts one by one (a machine can have hundreds);
    each one shows up for Nesting at once, and Production sees when it is cut.
    """
    design_job_id = models.CharField(max_length=64, db_index=True)
    part_no = models.CharField(max_length=60)
    part_name = models.CharField(max_length=255)
    material = models.CharField(max_length=120, blank=True, default='')
    thickness_mm = models.FloatField(null=True, blank=True)
    quantity = models.IntegerField(default=1)                  # pieces needed for the job
    file_name = models.CharField(max_length=255, blank=True, default='')
    file_url = models.TextField(blank=True, default='')
    file_size = models.CharField(max_length=64, blank=True, default='')
    revision = models.IntegerField(default=0)                  # goes up each time the drawing is replaced
    remarks = models.CharField(max_length=255, blank=True, default='')
    uploaded_by = models.CharField(max_length=150, blank=True, default='')
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['design_job_id', 'part_no', 'id']
        constraints = [models.UniqueConstraint(fields=['design_job_id', 'part_no'], name='one_part_no_per_design')]

    def __str__(self):
        return f'{self.part_no} {self.part_name}'


class PartImage(models.Model):
    """
    A picture or file added to a part in Cutting Work (a photo, a screenshot of the nesting, a PDF or DXF). The approver
    looks at it next to the drawing and checks that the design is right before the part is cut.
    """
    part = models.ForeignKey(DesignPart, on_delete=models.CASCADE, related_name='images')
    file_name = models.CharField(max_length=255)
    file_url = models.TextField()
    file_size = models.CharField(max_length=64, blank=True, default='')
    uploaded_by = models.CharField(max_length=150, blank=True, default='')
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f'{self.part.part_no}: {self.file_name}'
