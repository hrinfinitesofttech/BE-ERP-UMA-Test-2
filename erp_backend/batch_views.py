"""
POST /api/batch/  { "requests": [ {"id": "a", "path": "/items/"}, {"id": "b", "path": "/leads/?page_size=50"} ] }

Runs several GET requests inside one HTTP round trip and returns
{ "a": {"status": 200, "data": ...}, "b": {...} }. Every sub request goes through the normal view with the caller's
own login, so permissions and filters are exactly the same as when the call is made on its own.
A page that used to open 20-50 connections now opens one, which is what makes the screens load quickly.
"""
import json

from django.http import HttpResponse
from django.urls import Resolver404, resolve
from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate

from . import response_cache

MAX_REQUESTS = 40
_factory = APIRequestFactory()


def _run(user, token, path):
    if not isinstance(path, str) or not path.startswith('/') or path.startswith('//') or path.split('?')[0].rstrip('/').endswith('/batch'):
        return 400, b'{"error":"bad path"}'
    full = '/api' + path
    try:
        match = resolve(full.split('?')[0])
    except Resolver404:
        return 404, b'{"error":"not found"}'
    return response_cache.run_cached(user, full, lambda: _build(match, full, user, token))


def _build(match, full, user, token):
    sub = _factory.get(full, HTTP_ACCEPT='application/json')
    force_authenticate(sub, user=user, token=token)
    try:
        resp = match.func(sub, *match.args, **match.kwargs)
        if hasattr(resp, 'render'):
            resp.render()
        ctype = resp.get('Content-Type', '') if hasattr(resp, 'get') else ''
        if 'json' not in ctype:           # a file / pdf / csv: not for batching
            return 415, b'{"error":"not json"}'
        return resp.status_code, resp.content or b'null'
    except Exception:  # one broken endpoint must not break the others
        return 500, b'{"error":"server error"}'


@api_view(['POST'])
@permission_classes([permissions.IsAuthenticated])
def batch(request):
    items = request.data.get('requests') if isinstance(request.data, dict) else None
    if not isinstance(items, list) or not items:
        return Response({'error': 'requests must be a non-empty list'}, status=400)
    if len(items) > MAX_REQUESTS:
        return Response({'error': f'at most {MAX_REQUESTS} requests per batch'}, status=400)
    parts = []
    for i, item in enumerate(items):
        rid = str((item or {}).get('id', i)) if isinstance(item, dict) else str(i)
        path = (item or {}).get('path') if isinstance(item, dict) else None
        status, body = _run(request.user, request.auth, path)
        parts.append(b'%s:{"status":%d,"data":%s}' % (json.dumps(rid).encode(), status, body))
    return HttpResponse(b'{' + b','.join(parts) + b'}', content_type='application/json')


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def data_changes(request):
    """GET /api/data-changes/ -> {"changed": <number>}: the number grows whenever data is saved. The screens ask this
    tiny question every few seconds and only reload their lists when the answer is different."""
    return Response({'changed': str(response_cache.last_change())})
