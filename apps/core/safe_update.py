"""
Guard for every update made through a ModelSerializer.

Many serializers fill defaults while reading the request (an id / number, supplier 'Supplier', today's date ...).
That is right when a record is created, but on an update it did damage:
  * the id was regenerated, so saving created a NEW row (approving a PO made a copy "PO-2026-0002" and left the
    original un-approved);
  * a PATCH that only changed the status overwrote the supplier, dates, etc. with those defaults.
Rule applied here: an update never changes the primary key, and a partial update (PATCH) only writes the fields the
caller actually sent (or copies of those same values under another name).
"""
from decimal import Decimal

from rest_framework import serializers as drf


def _same(a, b):
    if a == b:
        return True
    try:
        if isinstance(a, (int, float, Decimal)) or isinstance(b, (int, float, Decimal)):
            return float(a) == float(b)
    except (TypeError, ValueError):
        return False
    return str(a) == str(b) if not isinstance(a, (dict, list)) and not isinstance(b, (dict, list)) else False


def _camel(k):
    p = k.split('_')
    return p[0] + ''.join(x[:1].upper() + x[1:] for x in p[1:])


def install():
    if getattr(drf.ModelSerializer, '_uma_safe_update', False):
        return
    original = drf.ModelSerializer.update

    def update(self, instance, validated_data):
        pk = instance._meta.pk.name
        if pk in validated_data and str(validated_data[pk]) != str(getattr(instance, pk)):
            validated_data.pop(pk)
        sent = getattr(self, 'initial_data', None)
        if self.partial and isinstance(sent, dict):
            names = set()
            for k in sent.keys():
                if isinstance(k, str):
                    names.add(k)
                    names.add(_camel(k))
            values = [v for v in sent.values() if v not in ('', None)]
            for k in list(validated_data.keys()):
                if k in names or _camel(k) in names:
                    continue
                v = validated_data[k]
                if any(_same(v, s) for s in values):
                    continue
                validated_data.pop(k)          # a default the serializer filled in, not something the user changed
        return original(self, instance, validated_data)

    drf.ModelSerializer.update = update
    drf.ModelSerializer._uma_safe_update = True
