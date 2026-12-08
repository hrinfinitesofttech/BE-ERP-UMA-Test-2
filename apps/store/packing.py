"""Sealed packets and loose (opened) stock. Issues use loose stock first, then open a new packet."""
from rest_framework import permissions, serializers, viewsets

from .models import ItemMaster, ItemPacking

TINY = 1e-6


def _clamp(packing):
    from .stock import total_for
    packing.loose_quantity = round(max(0.0, min(packing.loose_quantity, total_for(packing.item_code))), 3)
    packing.save(update_fields=['loose_quantity', 'updated_at'])


def track(code, qty, txn_type, sealed=False):
    """Called after every stock movement of an item (qty > 0 inward, < 0 outward)."""
    packing = ItemPacking.objects.select_for_update().filter(item_code__iexact=code).first()
    if not packing or packing.pack_size <= 0:
        return
    size = packing.pack_size
    if qty < 0:
        loose = packing.loose_quantity + qty
        while loose < -TINY:          # loose stock ran out: open a sealed packet
            loose += size
        packing.loose_quantity = loose
    elif txn_type == 'Material Return':
        if not sealed:
            packing.loose_quantity += qty
    else:                             # purchases arrive as whole packets; only an odd remainder is loose
        remainder = qty % size
        if TINY < remainder < size - TINY:
            packing.loose_quantity += remainder
    _clamp(packing)


class PackingSerializer(serializers.ModelSerializer):
    pack_size = serializers.FloatField(min_value=0.001)

    class Meta:
        model = ItemPacking
        fields = ['id', 'item_code', 'pack_name', 'pack_size', 'loose_quantity']

    def to_representation(self, packing):
        from .stock import find_item, total_for
        data = super().to_representation(packing)
        item = find_item(code=packing.item_code)
        total = round(total_for(packing.item_code), 3)
        sealed = round(max(0.0, total - packing.loose_quantity), 3)
        data.update(item_name=item.item_name if item else packing.item_code, uom=item.uom if item else '',
                    unit_cost=item.unit_cost if item else 0, total_quantity=total, sealed_quantity=sealed,
                    sealed_packs=int((sealed + TINY) // packing.pack_size) if packing.pack_size else 0)
        return data

    def validate_item_code(self, value):
        item = ItemMaster.objects.filter(item_code__iexact=value.strip()).first()
        if not item:
            raise serializers.ValidationError('No item with this code.')
        return item.item_code


class PackingViewSet(viewsets.ModelViewSet):
    queryset = ItemPacking.objects.all().order_by('item_code')
    serializer_class = PackingSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = None

    def perform_create(self, serializer):
        _clamp(serializer.save())

    def perform_update(self, serializer):
        _clamp(serializer.save())
