"""
Faster camelCase JSON renderer.

The stock djangorestframework-camel-case runs a regex over every key of every row on every response; for the big
lists (items, stock, attendance) that was about half of the server time. Keys repeat on every row, so each one is
converted once and remembered. The output is identical to the library's.
"""
import re
from functools import lru_cache

from django.utils.encoding import force_str
from django.utils.functional import Promise
from rest_framework.utils.serializer_helpers import ReturnDict

from djangorestframework_camel_case import render as _render
from djangorestframework_camel_case.util import camelize_re, underscore_to_camel

try:
    from djangorestframework_camel_case.util import is_iterable
except ImportError:  # pragma: no cover
    def is_iterable(obj):
        try:
            iter(obj)
            return True
        except TypeError:
            return False


@lru_cache(maxsize=8192)
def _camel_key(key):
    return re.sub(camelize_re, underscore_to_camel, key) if '_' in key else key


def fast_camelize(data, **options):
    ignore_fields = options.get('ignore_fields') or ()
    ignore_keys = options.get('ignore_keys') or ()
    return _walk(data, ignore_fields, ignore_keys)


def _walk(data, ignore_fields, ignore_keys):
    if isinstance(data, Promise):
        data = force_str(data)
    if isinstance(data, dict):
        new = ReturnDict(serializer=data.serializer) if isinstance(data, ReturnDict) else {}
        for key, value in data.items():
            if isinstance(key, Promise):
                key = force_str(key)
            new_key = _camel_key(key) if isinstance(key, str) else key
            if key not in ignore_fields and new_key not in ignore_fields:
                value = _walk(value, ignore_fields, ignore_keys)
            new[key if (key in ignore_keys or new_key in ignore_keys) else new_key] = value
        return new
    if isinstance(data, (str, bytes, int, float, bool)) or data is None:
        return data
    if is_iterable(data):
        return [_walk(item, ignore_fields, ignore_keys) for item in data]
    return data


_render.camelize = fast_camelize  # both renderers call this module-level name
