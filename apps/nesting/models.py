"""
Nesting & Plate Cutting.

    NestingWork   a cutting work: planning (nesting, plate chosen) -> requested (waiting for approval)
                  -> accepted / rejected -> cutting -> done
    NestingSheet  the Nesting sheet store: one row per lot of identical sheets (or left-over pieces)
    SheetUse      sheets taken from the store for a work, and what came back
    StockMovement every change of store stock (the store history)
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


class StockMovement(models.Model):
    sheet = models.ForeignKey(NestingSheet, on_delete=models.CASCADE, related_name='movements')
    work = models.ForeignKey(NestingWork, null=True, blank=True, on_delete=models.SET_NULL, related_name='movements')
    kind = models.CharField(max_length=10)             # add, take, return, offcut, adjust
    quantity = models.IntegerField()                   # + into the store, - out of it
    by = models.CharField(max_length=150, blank=True, default='')
    at = models.DateTimeField(auto_now_add=True)
    remarks = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-at', '-id']
