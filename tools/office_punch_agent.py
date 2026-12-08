"""
Office punch agent: run on an office computer when the ERP server itself cannot reach eTimeOffice
(PythonAnywhere free accounts may only call an allow-list of sites, and eTimeOffice is not on it).

It reads the punches from eTimeOffice and sends them to the ERP. Plain Python 3, nothing to install.

1. Copy this file to the office computer.
2. Put punch_agent.ini next to it:

    [etimeoffice]
    corporate_id = YOUR_CORPORATE_ID
    username = YOUR_MACHINE_USERNAME
    password = YOUR_MACHINE_PASSWORD

    [erp]
    url = https://erpuma.pythonanywhere.com/api
    username = YOUR_ERP_ADMIN_USERNAME
    password = YOUR_ERP_ADMIN_PASSWORD

3. First time (load old data):  python office_punch_agent.py --from 2026-11-01 --clean
   (--clean also removes machine entries in the ERP that the machine does not have, such as old test data)
4. Double-click install_punch_agent.bat once. From then on it runs by itself whenever this computer is on,
   checking every 30 seconds. What it did is written in punch_agent.log.
"""
import argparse
import base64
import configparser
import http.cookiejar
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

MACHINE_URL = 'https://api.etimeoffice.com/api'


def call(url, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {'Content-Type': 'application/json', 'User-Agent': 'UmaERP-PunchAgent', **(headers or {})}
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=180) as response:
        return json.loads(response.read().decode('utf-8'))


def machine(cfg, endpoint, params):
    m = cfg['etimeoffice']
    token = base64.b64encode(f"{m['corporate_id']}:{m['username']}:{m['password']}:true".encode()).decode()
    data = call(f'{MACHINE_URL}/{endpoint}?{urllib.parse.urlencode(params, safe="/:_")}', {'Authorization': f'Basic {token}'})
    if data.get('Error'):
        raise RuntimeError(f"eTimeOffice: {data.get('Msg')}")
    return data


def say(text):
    line = f'{datetime.now():%d/%m %H:%M:%S}  {text}'
    print(line, flush=True)
    log = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'punch_agent.log')
    mode = 'w' if os.path.exists(log) and os.path.getsize(log) > 1_000_000 else 'a'
    with open(log, mode, encoding='utf-8') as f:
        f.write(line + '\n')


_session = {'token': None, 'sent': None, 'sent_at': 0.0}

# ------------------------------------------------------------------------------------------------- older ERP server
# An ERP server without the "push" action must never be sent a sync request (it would invent punches). For such a
# server the attendance rows are written through its admin panel instead.

class Admin:
    def __init__(self, root, username, password):
        self.root = root
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.opener.open(f'{root}/admin/login/', timeout=90).read()
        page = self.form('/admin/login/?next=/admin/', {'username': username, 'password': password, 'next': '/admin/'})
        if '/login' in page.geturl():
            raise RuntimeError('ERP admin login failed')

    def form(self, path, data):
        token = next(c.value for c in self.jar if c.name == 'csrftoken')
        body = urllib.parse.urlencode({'csrfmiddlewaretoken': token, **data}).encode()
        return self.opener.open(urllib.request.Request(self.root + path, data=body, headers={'Referer': self.root + path}), timeout=120)


def as_list(data):
    return data.get('results', data) if isinstance(data, dict) else data


def minutes(value):
    try:
        h, m = str(value).split(':')
        return int(h) * 60 + int(m)
    except ValueError:
        return 0


def write_direct(cfg, url, token, start, end, inout):
    auth = {'Authorization': f'Bearer {token}'}
    codes = {m['machineEmpCode']: m['employeeId'] for m in as_list(call(f'{url}/hr/biometric-mappings/', auth))}
    staff = {u['id']: u for u in as_list(call(f'{url}/employees/', auth))}
    have = {(r['employeeId'], r['date']): r for r in as_list(call(
        f'{url}/hr/attendance-records/?date_from={start.isoformat()}&date_to={end.isoformat()}', auth))}
    admin, changed = None, 0
    for row in inout:
        first, last = (('' if row.get(k) in (None, '--:--') else row[k]) for k in ('INTime', 'OUTTime'))
        code = str(row.get('Empcode') or '').strip()
        if not code or not (first or last):
            continue
        day = datetime.strptime(row['DateString'], '%d/%m/%Y').date()
        employee = codes.get(code, f'EMP-{code}')
        if employee not in staff:
            parts = (row.get('Name') or f'Staff {code}').split()
            staff[employee] = call(f'{url}/employees/', auth, {
                'id': employee, 'username': f'user_{code}', 'firstName': parts[0], 'lastName': ' '.join(parts[1:]),
                'departmentName': 'Production & Operations', 'designation': 'Machine Staff'})
        old = have.get((employee, day.isoformat()))
        if old and (old.get('isManuallyApproved') or old.get('source') not in ('eTimeOffice Machine', 'Punch Machine')
                    or str(old.get('remarks') or '').startswith(('Regularized:', 'Missed Punch Approved'))):
            continue
        if old and old.get('source') == 'eTimeOffice Machine' and (old.get('firstIn'), old.get('lastOut')) == (first, last):
            continue
        late = minutes(row.get('Late_In'))
        half = '/2' in str(row.get('Status'))
        record_id = old['id'] if old else f'ATT-{day:%y%m%d}-{code}'
        data = {
            'id': record_id, 'employee_id': employee, 'employee_name': row.get('Name') or code,
            'department': staff[employee].get('departmentName') or 'Production & Operations', 'date': day.isoformat(),
            'shift_name': '', 'check_in': first, 'check_out': last, 'first_in': first, 'last_out': last,
            'punch_count': bool(first) + bool(last), 'total_hours': f"{minutes(row.get('WorkTime')) / 60:.2f}",
            'overtime_hours': f"{minutes(row.get('OverTime')) / 60:.2f}", 'late_minutes': late,
            'early_checkout_minutes': minutes(row.get('Erl_Out')) if last else 0,
            'status': 'Half Day' if half else ('Late' if late else 'Present'), 'source': 'eTimeOffice Machine',
            'remarks': '' if row.get('Remark') in (None, '--') else row['Remark'], '_save': 'Save',
        }
        if day < date.today() and not (first and last):
            data['is_missing_punch'] = 'on'
        if admin is None:
            erp = cfg['erp']
            admin = Admin(url.rsplit('/api', 1)[0], erp['username'], erp['password'])
        path = f'/admin/hr/attendancerecord/{record_id}/change/' if old else '/admin/hr/attendancerecord/add/'
        if admin.form(path, data).geturl().endswith(path):
            raise RuntimeError(f'ERP did not accept the attendance of {code} for {day}')
        changed += 1
    return changed


def push(cfg, start, end, clean=False):
    erp = cfg['erp']
    url = erp['url'].rstrip('/')
    while start <= end:
        upto = min(end, start + timedelta(days=30))
        a, b = start.strftime('%d/%m/%Y'), upto.strftime('%d/%m/%Y')
        payload = {
            'from_date': start.isoformat(), 'to_date': upto.isoformat(),
            'inout': machine(cfg, 'DownloadInOutPunchData', {'Empcode': 'ALL', 'FromDate': a, 'ToDate': b}).get('InOutPunchData') or [],
            'punches': machine(cfg, 'DownloadPunchData', {'Empcode': 'ALL', 'FromDate': f'{a}_00:00', 'ToDate': f'{b}_23:59'}).get('PunchData') or [],
        }
        body = json.dumps(payload, sort_keys=True)
        # Nothing new on the machine: stay quiet, but report in every minute so the ERP shows a current "last sync" time.
        if body != _session['sent'] or time.time() - _session['sent_at'] > 50:
            if not _session['token']:
                _session['token'] = call(f'{url}/auth/login/', body={'username': erp['username'], 'password': erp['password']})['access']
            auth = {'Authorization': f"Bearer {_session['token']}"}
            if 'lastError' in call(f'{url}/hr/punch-machine/sync/', auth):  # only the new server reports this
                result = call(f'{url}/hr/punch-machine/sync/', auth, {'action': 'push', 'payload': body, 'clean': clean})
                message = result.get('message') or result.get('error')
            else:
                message = f"{write_direct(cfg, url, _session['token'], start, upto, payload['inout'])} attendance days updated."
            if body != _session['sent']:
                say(f'{a} - {b}: {message}')
            _session['sent'], _session['sent_at'] = body, time.time()
        start = upto + timedelta(days=1)


def main():
    parser = argparse.ArgumentParser(description='Send eTimeOffice punches to the ERP.')
    parser.add_argument('--from', dest='start', type=date.fromisoformat, help='yyyy-mm-dd (default: yesterday)')
    parser.add_argument('--clean', action='store_true', help='With --from: remove ERP machine entries the machine does not have.')
    parser.add_argument('--watch', type=int, help='Keep running, checking every N seconds.')
    parser.add_argument('--config', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'punch_agent.ini'))
    args = parser.parse_args()
    if args.clean and (not args.start or args.watch):
        parser.error('--clean is a one-time clean-up: use it with --from and without --watch')
    cfg = configparser.ConfigParser(interpolation=None)
    if not cfg.read(args.config, encoding='utf-8'):
        raise SystemExit(f'Settings file not found: {args.config}')

    # A continuous run re-reads the last month when it starts and then every hour: this covers the time the computer
    # was off, and corrections made later in eTimeOffice to earlier days.
    start, full_at = args.start, 0
    while True:
        if args.watch and not start and time.time() - full_at > 3600:
            start = date.today() - timedelta(days=30)
        try:
            push(cfg, start or date.today() - timedelta(days=1), date.today(), args.clean)
            if start:
                full_at = time.time()
            start = None
        except urllib.error.HTTPError as e:
            if e.code == 401:
                _session['token'] = None
            say(f'Failed: HTTP {e.code} {e.read()[:200]!r}')
        except Exception as e:
            say(f'Failed: {e}')
        if not args.watch:
            break
        time.sleep(max(15, args.watch))


if __name__ == '__main__':
    main()
