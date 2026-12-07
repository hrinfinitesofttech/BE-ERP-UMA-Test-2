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

3. First time (load old data):  python office_punch_agent.py --from 2026-11-01
4. Double-click install_punch_agent.bat once. From then on it runs by itself whenever this computer is on,
   checking every 30 seconds. What it did is written in punch_agent.log.
"""
import argparse
import base64
import configparser
import json
import os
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


def push(cfg, start, end):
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
        # Nothing new on the machine: stay quiet, but report in every 2 minutes so the ERP knows we are alive.
        if body != _session['sent'] or time.time() - _session['sent_at'] > 120:
            if not _session['token']:
                _session['token'] = call(f'{url}/auth/login/', body={'username': erp['username'], 'password': erp['password']})['access']
            result = call(f'{url}/hr/punch-machine/sync/', {'Authorization': f"Bearer {_session['token']}"},
                          {'action': 'push', 'payload': body})
            if body != _session['sent']:
                say(f"{a} - {b}: {result.get('message') or result.get('error')}")
            _session['sent'], _session['sent_at'] = body, time.time()
        start = upto + timedelta(days=1)


def main():
    parser = argparse.ArgumentParser(description='Send eTimeOffice punches to the ERP.')
    parser.add_argument('--from', dest='start', type=date.fromisoformat, help='yyyy-mm-dd (default: yesterday)')
    parser.add_argument('--watch', type=int, help='Keep running, checking every N seconds.')
    parser.add_argument('--config', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'punch_agent.ini'))
    args = parser.parse_args()
    cfg = configparser.ConfigParser(interpolation=None)
    if not cfg.read(args.config, encoding='utf-8'):
        raise SystemExit(f'Settings file not found: {args.config}')

    # A continuous run first re-sends the last week, to cover the time this computer was switched off.
    start = args.start or (date.today() - timedelta(days=7) if args.watch else None)
    while True:
        try:
            push(cfg, start or date.today() - timedelta(days=1), date.today())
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
