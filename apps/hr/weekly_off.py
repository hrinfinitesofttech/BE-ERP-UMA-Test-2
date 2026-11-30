"""
The company's weekly off day.

Company rule: Weekly Off = Thursday. It is stored in PayrollSettings.weekly_off_day (Python weekday, Monday=0 ... Sunday=6)
so HR can change it. Attendance sheets, leave day counting and payroll all read it from here instead of assuming Sunday.
"""
import time

from django.db.models.signals import post_save

DAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
DEFAULT_WEEKLY_OFF = 3  # Thursday

_cache = {'value': None, 'at': 0.0}


def clear_cache(*args, **kwargs):
    _cache['value'] = None


def weekly_off_weekday():
    """Weekday number of the weekly off (cached for a few seconds: attendance loops ask once per day of the month)."""
    now = time.monotonic()
    if _cache['value'] is not None and now - _cache['at'] < 15:
        return _cache['value']
    try:
        from .models import PayrollSettings
        value = int(PayrollSettings.load().weekly_off_day)
        if not 0 <= value <= 6:
            value = DEFAULT_WEEKLY_OFF
    except Exception:
        value = DEFAULT_WEEKLY_OFF
    _cache['value'], _cache['at'] = value, now
    return value


def weekly_off_name():
    return DAY_NAMES[weekly_off_weekday()]


def is_weekly_off(day):
    """True when `day` (a date) is the company's weekly off."""
    return day.weekday() == weekly_off_weekday()


def _connect():
    from .models import PayrollSettings
    post_save.connect(clear_cache, sender=PayrollSettings, weak=False, dispatch_uid='hr_weekly_off_cache')


_connect()
