"""Daily-wage salary sheet: pay per hour worked, overtime after shift end, kharchi (advance) taken off the salary."""
from django.db import models
from django.utils import timezone


class WageSettings(models.Model):
    shift_start = models.CharField(max_length=5, default='08:30')
    shift_end = models.CharField(max_length=5, default='20:00')
    break_minutes = models.IntegerField(default=30)
    grace_minutes = models.IntegerField(default=15)          # arriving this late still counts from shift start
    ot_multiplier = models.FloatField(default=1)
    ot_block_minutes = models.IntegerField(default=1)        # 30 = overtime counts only in full half hours
    kharchi_day = models.IntegerField(default=22)
    kharchi_limit = models.IntegerField(default=3000)        # per employee per month

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class WageProfile(models.Model):
    """What one employee earns for a full day; own timing only when it differs from the company's."""
    employee_id = models.CharField(max_length=64, unique=True)
    daily_rate = models.FloatField(default=0)
    shift_start = models.CharField(max_length=5, blank=True, default='')
    shift_end = models.CharField(max_length=5, blank=True, default='')
    updated_by = models.CharField(max_length=150, blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)


class WageAdvance(models.Model):
    KINDS = [('kharchi', 'Kharchi'), ('deduction', 'Other deduction'), ('addition', 'Other addition')]

    employee_id = models.CharField(max_length=64)
    month = models.CharField(max_length=7)                   # salary month it is settled in, YYYY-MM
    kind = models.CharField(max_length=10, choices=KINDS, default='kharchi')
    amount = models.FloatField()
    date = models.DateField(default=timezone.localdate)
    note = models.CharField(max_length=200, blank=True, default='')
    given_by = models.CharField(max_length=150, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date', 'id']


class WagePayment(models.Model):
    """Salary given for one month. Keeps the figures of that day, so later changes cannot rewrite what was paid."""
    employee_id = models.CharField(max_length=64)
    month = models.CharField(max_length=7)
    figures = models.JSONField(default=dict)
    amount_paid = models.FloatField()
    balance = models.FloatField(default=0)                   # negative: taken more than earned, recovered next month
    mode = models.CharField(max_length=20, default='Cash')
    paid_date = models.DateField(default=timezone.localdate)
    paid_by = models.CharField(max_length=150, blank=True, default='')

    class Meta:
        unique_together = [('employee_id', 'month')]
