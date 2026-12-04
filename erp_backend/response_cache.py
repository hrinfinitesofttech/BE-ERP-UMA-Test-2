"""
Ready-made answers for list screens.

With hundreds of rows per table, building a list answer (query + serializer + JSON) takes seconds on the live
server, and the same lists are asked for again and again (every page visit, every /batch/ call). This keeps the
finished JSON of each GET answer, per user, and throws it away as soon as the data behind it changes:

* while an answer is built, the database tables it reads are noted (from the SQL that runs);
* whenever any request writes to a table (INSERT / UPDATE / DELETE, whatever the endpoint), every kept answer that
  read that table is dropped at once, so a new or changed record shows on the very next request, for every user;
  answers that did not read that table stay ready;
* the changed tables are also written to a small file, so other server processes drop their answers too;
* an answer is never older than MAX_AGE seconds (for figures that depend on the clock, e.g. "overdue", and for
  writes made outside the web app, e.g. a management command);
* answers are kept compressed, and the store is capped (least recently used answers are dropped first).

Only plain JSON answers with status 200 are kept. Personal / clock-driven endpoints are never kept (see SKIP).
"""
import gzip
import json
import os
import re
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager

from django.conf import settings
from django.db import connection

MAX_AGE = 900                     # seconds
MAX_BYTES = 64 * 1024 * 1024      # compressed size of all kept answers together
MAX_ONE = 24 * 1024 * 1024        # answers bigger than this (uncompressed) are not kept
SKIP = ('/auth/', '/notification', '/health', '/batch', '/export', '/download', '/pdf', '/print', '/csv', '/zip',
        'today', '/me/', '/my', 'punch', 'check', 'nocache', '/deleted', 'audit', 'backup', 'session', 'data-changes')
# writes to these tables never change what a list screen shows
IGNORED_TABLES = ('token_blacklist', 'django_session', 'django_admin_log', 'core_auditlog', 'core_notification',
                  'core_recordversion', 'core_fieldaudithistory', 'integration_globalactivitylog')
_LAST_LOGIN = re.compile(r'^\s*UPDATE\s+"authentication_user"\s+SET\s+"last_login"\s*=\s*%s\s+WHERE', re.I)
_IDENT = re.compile(r'"([A-Za-z0-9_]+)"')
_WRITE = ('INSERT', 'UPDATE', 'DELETE', 'REPLACE')

_lock = threading.Lock()
_store = OrderedDict()            # key -> (made_at_ns, frozenset(tables), gzip bytes)
_size = 0
_file_seen = None
_VERSION_FILE = os.path.join(str(getattr(settings, 'BASE_DIR', '.')), '.data_version')
_tables_cache = None


def _known_tables():
    global _tables_cache
    if _tables_cache is None:
        from django.apps import apps
        _tables_cache = frozenset(m._meta.db_table for m in apps.get_models(include_auto_created=True))
    return _tables_cache


def tables_in(sql):
    known = _known_tables()
    return {t for t in _IDENT.findall(sql or '') if t in known}


class Tracker:
    """Notes the tables read and written by the SQL that runs while it is installed."""

    def __init__(self):
        self.read, self.written = set(), set()

    def __call__(self, execute, sql, params, many, context):
        try:
            head = (sql or '').lstrip()[:8].upper()
            names = tables_in(sql)
            if head.startswith(_WRITE):
                if not _LAST_LOGIN.match(sql or ''):
                    self.written |= {t for t in names if not t.startswith(IGNORED_TABLES)}
            else:
                self.read |= names
        except Exception:
            pass
        return execute(sql, params, many, context)


@contextmanager
def tracking():
    t = Tracker()
    with connection.execute_wrapper(t):
        yield t


# --------------------------------------------------------------------------- the store
def _drop(key):
    global _size
    old = _store.pop(key, None)
    if old:
        _size -= len(old[2])


def _drop_tables(tables, since_ns=None):
    for k in [k for k, (made, tabs, _) in _store.items() if tabs & tables and (since_ns is None or made <= since_ns)]:
        _drop(k)


def _read_file():
    try:
        with open(_VERSION_FILE) as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _sync_file():
    """Another process wrote data: drop the answers that read the tables it changed."""
    global _file_seen
    try:
        m = os.stat(_VERSION_FILE).st_mtime_ns
    except OSError:
        return
    if m == _file_seen:
        return
    _file_seen = m
    changed = _read_file()
    for k in [k for k, (made, tabs, _) in _store.items() if any(changed.get(t, 0) >= made for t in tabs)]:
        _drop(k)


def tables_changed(tables):
    """Call after data in these tables changed: every answer that read one of them is dropped, here and elsewhere."""
    global _file_seen
    tables = set(tables)
    if not tables:
        return
    now = time.time_ns()
    with _lock:
        _drop_tables(tables)
        state = _read_file()
        cutoff = now - (MAX_AGE + 60) * 10 ** 9
        state = {t: v for t, v in state.items() if v > cutoff}
        state.update({t: now for t in tables})
        try:
            with open(_VERSION_FILE, 'w') as fh:
                json.dump(state, fh)
            _file_seen = os.stat(_VERSION_FILE).st_mtime_ns
        except OSError:
            pass


def clear():
    with _lock:
        _store.clear()
        global _size
        _size = 0


def cacheable(path):
    p = path.lower()
    return p.startswith('/api/') and not any(s in p for s in SKIP)


def key_for(user, full_path):
    return f'{getattr(user, "pk", "")}|{full_path}'


def get(key):
    """The kept JSON (gzip bytes) for this key, or None."""
    with _lock:
        _sync_file()
        hit = _store.get(key)
        if not hit:
            return None
        if time.time_ns() - hit[0] > MAX_AGE * 10 ** 9:
            _drop(key)
            return None
        _store.move_to_end(key)
        return hit[2]


def put(key, raw_json, tables, started_ns):
    """Keep an answer. Not kept when one of its tables changed while it was being built."""
    global _size
    if not raw_json or len(raw_json) > MAX_ONE or not tables:
        return
    packed = gzip.compress(raw_json, compresslevel=5)
    with _lock:
        _sync_file()
        state = _read_file()
        if any(state.get(t, 0) >= started_ns for t in tables):
            return
        _drop(key)
        _store[key] = (started_ns, frozenset(tables), packed)
        _size += len(packed)
        while _size > MAX_BYTES and _store:
            _drop(next(iter(_store)))


def last_change():
    """Time (ns) of the latest data change any process has written down; 0 when none is known."""
    state = _read_file()
    return max(state.values()) if state else 0


def stats():
    with _lock:
        return {'answers': len(_store), 'bytes': _size}


def run_cached(user, full_path, build):
    """For /batch/: (status, json bytes) from the store, else from build() (kept when it is a 200 JSON answer).
    Writes that build() makes are handled like any other write."""
    key = key_for(user, full_path) if cacheable(full_path) else None
    if key:
        packed = get(key)
        if packed is not None:
            return 200, gzip.decompress(packed)
    started = time.time_ns()
    with tracking() as t:
        status, body = build()
    if t.written:
        tables_changed(t.written)
    elif key and status == 200:
        put(key, body, t.read, started)
    return status, body


class ResponseCacheMiddleware:
    """Serves kept answers for GET /api/... and drops the answers a request's writes make out of date."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if not path.startswith('/api/'):
            return self.get_response(request)
        key = None
        simulated = any(k.startswith(('HTTP_X_SIMULATE', 'HTTP_X_USER_')) for k in request.META)
        if request.method == 'GET' and cacheable(path) and not simulated:
            user = self._user(request)
            if user is not None:
                key = key_for(user, request.get_full_path())
                packed = get(key)
                if packed is not None:
                    return self._answer(request, packed)
        started = time.time_ns()
        with tracking() as t:
            response = self.get_response(request)
        if t.written:
            tables_changed(t.written)
        elif key and self._keepable(response):
            put(key, response.content, t.read, started)
            response['X-Cache'] = 'MISS'
        return response

    @staticmethod
    def _keepable(response):
        return (response.status_code == 200 and not response.streaming and 'json' in response.get('Content-Type', '')
                and not response.has_header('Content-Encoding'))

    @staticmethod
    def _user(request):
        """The signed-in user (JWT), or None. Anonymous requests are never cached."""
        try:
            from rest_framework_simplejwt.authentication import JWTAuthentication
            res = JWTAuthentication().authenticate(request)
            return res[0] if res else None
        except Exception:
            return None

    @staticmethod
    def _answer(request, packed):
        from django.http import HttpResponse
        if 'gzip' in request.META.get('HTTP_ACCEPT_ENCODING', ''):
            resp = HttpResponse(packed, content_type='application/json')
            resp['Content-Encoding'] = 'gzip'
            resp['Vary'] = 'Accept-Encoding'
        else:
            resp = HttpResponse(gzip.decompress(packed), content_type='application/json')
        resp['X-Cache'] = 'HIT'
        return resp
