"""
eTimeOffice punch machine sync.

The machine is the source of truth: DownloadInOutPunchData gives one row per employee per day (IN, OUT, hours, late),
DownloadPunchData gives every single punch. Nothing is ever invented - if the machine cannot be reached the sync
fails with the reason.

`fetch_range` talks to the machine, `apply` writes to the ERP. They are separate so that an office computer can
fetch and push the data when the hosting server is not allowed to reach eTimeOffice (tools/office_punch_agent.py).
"""
import json
import logging
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from apps.authentication.models import User
from .models import AttendanceRecord, BiometricEmployeeMapping, PunchLog, PunchMachineConfig, ShiftMaster

logger = logging.getLogger(__name__)

SOURCE = 'eTimeOffice Machine'
# Sources written by machine syncs (current and older versions). Only these may ever be removed by a clean-up.
MACHINE_SOURCES = (SOURCE, 'Punch Machine', 'Biometric Machine API')
IMPORT_NOTE = 'Imported from eTimeOffice Machine'
IMPORT_DESIGNATION = 'Machine Staff'
CHUNK_DAYS = 31
MAX_CATCH_UP_DAYS = 93


class MachineError(Exception):
    pass


def active_config():
    """The machine to sync. The public demo account ('support') is used only when nothing else is configured."""
    configs = PunchMachineConfig.objects.filter(is_active=True).order_by('-updated_at')
    return configs.exclude(corporate_id__iexact='support').first() or configs.first()


def _save_sync_state(config, *, ok, records=0, punches=0, new_logs=0, updated=0, error=''):
    """Store compact latest sync outcome in PunchMachineConfig.last_record_token (shared across all workers)."""
    if not config:
        return
    try:
        err = ' '.join(str(error or '').split())[:110]
        payload = {
            'ok': bool(ok),
            'in': int(records or 0),
            'p': int(punches or 0),
            'new': int(new_logs or 0),
            'upd': int(updated or 0),
            'at': timezone.now().isoformat(timespec='seconds'),
        }
        if err:
            payload['err'] = err
        raw = json.dumps(payload, separators=(',', ':'))
        if len(raw) > 255:
            payload.pop('err', None)
            raw = json.dumps(payload, separators=(',', ':'))[:255]
        config.last_record_token = raw
        config.save(update_fields=['last_record_token', 'updated_at'])
    except Exception:
        pass


def read_sync_state(config):
    """Read compact sync outcome dict saved by _save_sync_state, or {}."""
    if not config or not config.last_record_token:
        return {}
    try:
        data = json.loads(config.last_record_token)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@contextmanager
def _sync_lock(blocking=True):
    """Cross-process file lock so Gunicorn workers, manual sync and auto-sync never overlap on SQLite."""
    path = os.path.join(tempfile.gettempdir(), 'uma_erp_punch_sync.lock')
    fh = None
    acquired = False
    try:
        import fcntl  # Linux / VPS
        fh = open(path, 'a+')
        flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fh.fileno(), flags)
        acquired = True
    except ImportError:
        acquired = True  # Windows dev fallback
    except BlockingIOError:
        acquired = False
    except Exception:
        acquired = True
    try:
        yield acquired
    finally:
        if fh is not None:
            try:
                if acquired:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass


# ------------------------------------------------------------------------------------------------- machine API

def _get(config, endpoint, params):
    query = urllib.parse.urlencode(params, safe='/:_')
    url = f"{config.base_url.rstrip('/')}/{endpoint}?{query}"
    headers = config.get_auth_header()
    last_err = None
    for attempt in range(2):
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode('utf-8'))
            break
        except urllib.error.HTTPError as e:
            if e.code >= 500 and attempt == 0:
                last_err = MachineError(f'eTimeOffice server error (HTTP {e.code}). Retrying...')
                time.sleep(1.5)
                continue
            raise MachineError(f'eTimeOffice rejected the request (HTTP {e.code}). Check Corporate ID, username and password.')
        except Exception as e:
            last_err = MachineError(f'This server cannot reach eTimeOffice: {e}')
            if attempt == 0:
                time.sleep(1.5)
                continue
            raise last_err
    else:
        raise last_err
    if data.get('Error'):
        raise MachineError(f"eTimeOffice: {data.get('Msg') or 'unknown error'}")
    return data


def fetch_range(config, start, end):
    """Day rows and raw punches for start..end (dates, inclusive)."""
    inout, punches = [], []
    while start <= end:
        upto = min(end, start + timedelta(days=CHUNK_DAYS - 1))
        a, b = start.strftime('%d/%m/%Y'), upto.strftime('%d/%m/%Y')
        inout += _get(config, 'DownloadInOutPunchData', {'Empcode': 'ALL', 'FromDate': a, 'ToDate': b}).get('InOutPunchData') or []
        punches += _get(config, 'DownloadPunchData', {'Empcode': 'ALL', 'FromDate': f'{a}_00:00', 'ToDate': f'{b}_23:59'}).get('PunchData') or []
        start = upto + timedelta(days=1)
    return inout, punches


# ------------------------------------------------------------------------------------------------- employees

def _norm(name):
    return ' '.join(str(name or '').split()).casefold()


def resolve_employee(code, card_no=''):
    """
    ERP user for a machine code: explicit mapping, then card number, then a staff account imported from the machine.
    Never guesses from look-alike ids (machine code 0002 is not employee EMP-002).
    """
    code, card_no = str(code or '').strip(), str(card_no or '').strip()
    mappings = BiometricEmployeeMapping.objects.filter(is_active=True).select_related('employee')
    mapping = (mappings.filter(machine_emp_code=code).first() if code else None) or \
              (mappings.filter(device_card_no=card_no).first() if card_no else None)
    if mapping:
        return mapping.employee if mapping.employee.is_active else None
    if not code:
        return None
    return User.objects.filter(id=f'EMP-{code}', designation=IMPORT_DESIGNATION, is_active=True).first()


class _Directory:
    """Machine code -> ERP user, creating the employee the first time a code is seen."""

    def __init__(self):
        self.mappings = {m.machine_emp_code: m for m in BiometricEmployeeMapping.objects.select_related('employee')}
        self.cache = {}
        self.created = 0

    def get(self, code, name):
        if code not in self.cache:
            self.cache[code] = self._resolve(code, name)
        return self.cache[code]

    def _resolve(self, code, name):
        mapping = self.mappings.get(code)
        if mapping and mapping.is_active:
            user = mapping.employee
            if not user.is_active:
                return None
            if mapping.notes == IMPORT_NOTE and user.designation == IMPORT_DESIGNATION and name and _norm(user.name) != _norm(name):
                self._rename(user, name)
                mapping.employee_name = user.name
                mapping.save()
            return user

        user = None
        for candidate in User.objects.filter(id__in=[f'EMP-{code}', code]):
            if candidate.designation == IMPORT_DESIGNATION or _norm(candidate.name) == _norm(name):
                user = candidate
                break
        if user and not user.is_active:
            return None
        if not user:
            user = self._create(code, name)
        BiometricEmployeeMapping.objects.update_or_create(
            machine_emp_code=code,
            defaults={'employee': user, 'employee_name': user.name, 'is_active': True, 'notes': IMPORT_NOTE},
        )
        return user

    @staticmethod
    def _rename(user, name):
        parts = name.split()
        user.first_name, user.last_name = parts[0], ' '.join(parts[1:])
        user.save(update_fields=['first_name', 'last_name'])

    def _create(self, code, name):
        def free(field, wanted):
            value, n = wanted, 1
            while User.objects.filter(**{field: value}).exists():
                n += 1
                value = f'{wanted}-{n}'
            return value

        parts = (name or f'Staff {code}').split()
        user = User(
            id=free('id', f'EMP-{code}'), username=free('username', f'user_{code}'),
            first_name=parts[0], last_name=' '.join(parts[1:]),
            department_name='Production & Operations', designation=IMPORT_DESIGNATION, is_active=True,
        )
        user.set_unusable_password()  # HR sets a password when this person should be able to log in
        user.save()
        self.created += 1
        return user


# ------------------------------------------------------------------------------------------------- parsing

def _time(value):
    value = str(value or '').strip()
    return '' if value in ('', '--:--') else value


def _minutes(value):
    try:
        hours, minutes = _time(value).split(':')
        return int(hours) * 60 + int(minutes)
    except ValueError:
        return 0


def _punch_datetime(value):
    for fmt in ('%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M'):
        try:
            return timezone.make_aware(datetime.strptime(str(value), fmt))
        except ValueError:
            continue
    return None


def _status(machine_status, late_minutes):
    code = str(machine_status or '').upper()
    if code == 'HD' or '/2' in code or '½' in code:
        return 'Half Day'
    return 'Late' if late_minutes > 0 else 'Present'


def _hand_corrected(record):
    return (record.is_manually_approved or record.source == 'Manual Override'
            or record.remarks.startswith(('Regularized:', 'Missed Punch Approved')))


# ------------------------------------------------------------------------------------------------- writing

def save_day(user, day, values, existing):
    """Create or update one attendance day. Returns True when something changed."""
    if existing and _hand_corrected(existing):
        return False
    if existing and existing.source == 'Web Punch Portal':
        ins = [t for t in (existing.check_in, values['check_in']) if t]
        outs = [t for t in (existing.check_out, values['check_out']) if t]
        values = {**values, 'check_in': min(ins) if ins else '', 'check_out': max(outs) if outs else ''}
        values['first_in'], values['last_out'] = values['check_in'], values['check_out']
    values = {
        **values,
        'employee_name': (user.name or user.username)[:128],
        'department': user.department_name or '',
        'source': SOURCE,
    }
    record = existing or AttendanceRecord(employee_id=user.id, date=day)
    if existing and all(str(getattr(existing, k)) == str(v) or getattr(existing, k) == v for k, v in values.items()):
        return False
    for key, value in values.items():
        setattr(record, key, value)
    record.save()
    return True


def apply(config, start, end, inout, punches, dry_run=False, clean=False, mode='date_range'):
    """
    Write machine data into the ERP. Safe to run again for the same period.
    clean=True also removes machine-sourced punches / days in the period that the machine does not have
    (for example the made-up rows an older version wrote when the machine could not be reached).
    """
    empty_response = not inout and not punches
    with transaction.atomic():
        result = _apply(start, end, inout, punches, clean)
        if dry_run:
            transaction.set_rollback(True)
        else:
            # Never bump last_sync_time when eTimeOffice returned 0 day rows AND 0 punches:
            # otherwise the UI shows a fresh sync timestamp even though nothing arrived.
            update_fields = ['updated_at']
            if not empty_response:
                config.last_sync_time = timezone.now()
                update_fields.append('last_sync_time')
                # The machine lists everybody it has for today, punched or not: that is the staff attendance is about.
                today = timezone.localdate().strftime('%d/%m/%Y')
                codes = sorted({str(r.get('Empcode') or '').strip() for r in inout if r.get('DateString') == today} - {''})
                if codes:
                    config.machine_codes = codes
                    update_fields.append('machine_codes')
                config.save(update_fields=update_fields)
            _save_sync_state(
                config,
                ok=not empty_response,
                records=result['records_fetched'],
                punches=result['punches_fetched'],
                new_logs=result['new_logs_saved'],
                updated=result['attendance_processed'],
                error='eTimeOffice returned 0 rows for this date range.' if empty_response else '',
            )

    result.update({
        'success': True, 'dry_run': dry_run, 'sync_mode': mode,
        'empty': empty_response,
        'from_date': start.isoformat(), 'to_date': end.isoformat(),
        'sync_time': timezone.now().isoformat(),
    })
    if empty_response:
        result['warning'] = 'eTimeOffice returned 0 day rows and 0 punches — last sync time and existing data were kept unchanged.'
    result['message'] = (
        ('Preview only, nothing saved: ' if dry_run else '')
        + f"{result['records_fetched']} day rows and {result['punches_fetched']} punches from the machine; "
        + f"{result['new_logs_saved']} new punches, {result['attendance_processed']} attendance days updated, "
        + f"{result['employees_created']} new employees."
        + (f" Removed {result['removed_logs']} punches and {result['removed_attendance']} days not on the machine." if clean else '')
        + (' (0 rows returned — existing data kept.)' if empty_response else '')
    )
    return result


def _apply(start, end, inout, punches, clean):
    today = timezone.localdate()
    directory = _Directory()
    shift = ShiftMaster.objects.filter(status='Active').first()

    # raw punches
    raw = {}
    for row in punches:
        code = str(row.get('Empcode') or '').strip()
        when = _punch_datetime(row.get('PunchDate'))
        if code and when:
            raw[(code, when)] = row
    raw_days = {}
    for code, when in raw:
        local = timezone.localtime(when)
        raw_days.setdefault((code, local.date()), []).append(local.strftime('%H:%M'))

    known = {(log.emp_code, log.punch_datetime): log
             for log in PunchLog.objects.filter(punch_date__gte=start, punch_date__lte=end)}
    new_logs, unmapped = [], 0
    for (code, when), row in raw.items():
        name = str(row.get('Name') or '').strip()
        user = directory.get(code, name)
        unmapped += user is None
        log = known.get((code, when))
        if log:
            if user and log.erp_employee_id != user.id:
                log.erp_employee, log.is_mapped, log.synced_to_attendance, log.sync_error = user, True, True, ''
                log.save()
            continue
        log = PunchLog(
            emp_code=code, emp_name=name[:128], punch_datetime=when, punch_date=timezone.localtime(when).date(),
            m_flag=str(row.get('M_Flag') or '')[:32], machine_id=str(row.get('mcid') or '')[:64],
            emp_card_no=str(row.get('EmpcardNo') or '')[:64], erp_employee=user, is_mapped=user is not None,
            synced_to_attendance=user is not None,
            sync_error='' if user else f'Unmapped machine employee code: {code}',
        )
        log.id = _log_id()
        new_logs.append(log)
    PunchLog.objects.bulk_create(new_logs, batch_size=500)

    # attendance days
    records = {(r.employee_id, r.date): r for r in AttendanceRecord.objects.filter(date__gte=start, date__lte=end)}
    changed = 0
    for row in inout:
        code = str(row.get('Empcode') or '').strip()
        try:
            day = datetime.strptime(str(row.get('DateString')), '%d/%m/%Y').date()
        except ValueError:
            continue
        if not code:
            continue
        user = directory.get(code, str(row.get('Name') or '').strip())
        if not user:
            continue
        first, last = _time(row.get('INTime')), _time(row.get('OUTTime'))
        if not first and not last:
            times = sorted(set(raw_days.get((code, day), [])))
            if day < today and times and times[-1] < '05:00':
                times = []  # a night-shift OUT after midnight is not attendance on the new day
            first, last = (times[0], times[-1] if len(times) > 1 else '') if times else ('', '')
        existing = records.get((user.id, day))
        if not first and not last:
            # No punch: the ERP itself decides Absent / Leave / Holiday / Weekly Off, so keep no row.
            if existing and existing.source in MACHINE_SOURCES and not _hand_corrected(existing) \
                    and (clean or not (existing.check_in or existing.check_out)):
                existing.delete()
                del records[(user.id, day)]
                changed += 1
            continue
        late = _minutes(row.get('Late_In'))
        remark = str(row.get('Remark') or '').strip()
        values = {
            'shift_name': shift.shift_name if shift else '',
            'check_in': first, 'check_out': last, 'first_in': first, 'last_out': last,
            'punch_count': max(len(set(raw_days.get((code, day), []))), bool(first) + bool(last)),
            'total_hours': round(_minutes(row.get('WorkTime')) / 60, 2),
            'overtime_hours': round(_minutes(row.get('OverTime')) / 60, 2),
            'late_minutes': late,
            'early_checkout_minutes': _minutes(row.get('Erl_Out')) if last else 0,
            'status': _status(row.get('Status'), late),
            'is_missing_punch': day < today and not (first and last),
            'remarks': '' if remark == '--' else remark,
        }
        changed += save_day(user, day, values, existing)

    removed_logs = removed_days = 0
    if clean and raw:  # an empty answer from the machine must never wipe saved data
        # People who have left are deleted from the machine, and it then returns nothing about them:
        # that is not proof their past punches are wrong, so only touch people the machine still knows.
        still_there = {str(row.get('Empcode') or '').strip() for row in inout} | {code for code, _ in raw}
        stale = [log.pk for key, log in known.items() if key not in raw and (key[0] in still_there or not key[0].isdigit())]
        their_ids = {directory.cache[c].id for c in still_there if directory.cache.get(c)}
        removed_logs = len(stale)
        for i in range(0, len(stale), 500):
            PunchLog.objects.filter(pk__in=stale[i:i + 500]).delete()
        on_machine = {(directory.cache[code].id, day) for code, day in raw_days if directory.cache.get(code)}
        for record in AttendanceRecord.objects.filter(date__gte=start, date__lte=end, source__in=MACHINE_SOURCES):
            # rows written by the old code (another source name) were invented; ours for a former employee are real
            ours_for_someone_gone = record.source == SOURCE and record.employee_id not in their_ids
            if (record.employee_id, record.date) not in on_machine and not ours_for_someone_gone and not _hand_corrected(record):
                record.delete()
                removed_days += 1

    return {
        'records_fetched': len(inout), 'punches_fetched': len(raw), 'new_logs_saved': len(new_logs),
        'attendance_processed': changed, 'employees_created': directory.created, 'unmapped_logs': unmapped,
        'removed_logs': removed_logs, 'removed_attendance': removed_days,
    }


def _log_id():
    import uuid
    return f'PL-{uuid.uuid4().hex[:16].upper()}'


def default_start(config, today):
    """Where "sync new punches" begins: the day before the last good sync, or last month on the first run."""
    if config.last_sync_time:
        start = timezone.localtime(config.last_sync_time).date() - timedelta(days=1)
        return max(start, today - timedelta(days=MAX_CATCH_UP_DAYS))
    return (today.replace(day=1) - timedelta(days=1)).replace(day=1)


def sync(config, start=None, end=None, dry_run=False, clean=False, mode='incremental', blocking=True):
    """Fetch from the machine and save. Returns a result dict; never raises for machine problems."""
    today = timezone.localdate()
    end = end or today
    start = start or default_start(config, today)
    with _sync_lock(blocking=blocking) as acquired:
        if not acquired:
            return {'success': False, 'busy': True, 'error': 'Biometric sync is already running.', 'sync_mode': mode}
        try:
            inout, punches = fetch_range(config, start, end)
        except MachineError as e:
            logger.warning('Punch sync failed: %s', e)
            if not dry_run:
                _save_sync_state(config, ok=False, error=str(e))
            return {'success': False, 'error': str(e), 'sync_mode': mode}
        return apply(config, start, end, inout, punches, dry_run=dry_run, clean=clean, mode=mode)


def rebuild_days_from_logs():
    """After HR maps an unknown machine code: turn its saved punches into attendance days."""
    pending = PunchLog.objects.filter(synced_to_attendance=False, is_mapped=True, erp_employee__isnull=False)
    days = {(log.erp_employee_id, log.punch_date) for log in pending}
    today = timezone.localdate()
    changed = 0
    for emp_id, day in days:
        logs = list(PunchLog.objects.filter(erp_employee_id=emp_id, punch_date=day).select_related('erp_employee').order_by('punch_datetime'))
        times = sorted({timezone.localtime(log.punch_datetime).strftime('%H:%M') for log in logs})
        first, last = times[0], times[-1] if len(times) > 1 else ''
        values = {
            'check_in': first, 'check_out': last, 'first_in': first, 'last_out': last, 'punch_count': len(times),
            'total_hours': round((_minutes(last) - _minutes(first)) / 60, 2) if last else 0,
            'status': 'Present', 'is_missing_punch': day < today and not last,
        }
        existing = AttendanceRecord.objects.filter(employee_id=emp_id, date=day).first()
        changed += save_day(logs[0].erp_employee, day, values, existing)
    pending.update(synced_to_attendance=True)
    return changed
