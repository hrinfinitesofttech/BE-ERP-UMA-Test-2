"""Nesting -> Job Work: send parts to an outside vendor, receive them back, check the vendor's bill."""
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from rest_framework import permissions, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.rbac_permissions import is_admin

from .models import JobWorkBill, JobWorkMovement, JobWorkOrder, JobWorkRequest, JobWorkVendor


def _name(user):
    return user.get_full_name() or user.get_username()


def _qty(value):
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        raise serializers.ValidationError({'items': 'Quantity must be a number.'})
    if number < 0:
        raise serializers.ValidationError({'items': 'Quantity cannot be negative.'})
    return round(number, 3)


def clean_lines(items, with_rate=False):
    lines = []
    for item in items or []:
        name = str(item.get('name') or '').strip()
        if not name:
            continue
        qty = _qty(item.get('qty'))
        if qty <= 0:
            raise serializers.ValidationError({'items': f'Enter the quantity of {name}.'})
        line = {'line': len(lines) + 1, 'name': name, 'qty': qty, 'unit': str(item.get('unit') or 'Nos').strip()}
        if with_rate:
            line['rate'] = _qty(item.get('rate'))
        lines.append(line)
    if not lines:
        raise serializers.ValidationError({'items': 'Add at least one item.'})
    return lines


def totals_of(order):
    """Per line: ordered, sent, received good, rejected and what is still with the vendor."""
    rows = {i['line']: {'line': i['line'], 'name': i['name'], 'unit': i.get('unit', ''), 'rate': i.get('rate', 0),
                        'ordered': i['qty'], 'sent': 0, 'received': 0, 'rejected': 0} for i in order.items}
    for move in order.movements.all():
        for item in move.items:
            row = rows.get(item.get('line'))
            if not row:
                continue
            if move.kind == 'outward':
                row['sent'] += item.get('qty', 0)
            else:
                row['received'] += item.get('qty', 0)
                row['rejected'] += item.get('rejected', 0)
    for row in rows.values():
        for key in ('sent', 'received', 'rejected'):
            row[key] = round(row[key], 3)
        row['with_vendor'] = round(row['sent'] - row['received'] - row['rejected'], 3)
        row['to_send'] = round(row['ordered'] - row['sent'], 3)
    return list(rows.values())


def status_of(order, rows):
    if order.cancelled:
        return 'cancelled'
    sent = sum(r['sent'] for r in rows)
    back = sum(r['received'] + r['rejected'] for r in rows)
    if not sent:
        return 'open'
    if all(r['to_send'] <= 0 and r['with_vendor'] <= 0 for r in rows):
        return 'completed'
    return 'part_received' if back else 'with_vendor'


class VendorSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobWorkVendor
        fields = '__all__'


class RequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobWorkRequest
        fields = '__all__'
        read_only_fields = ['number', 'status', 'decided_by', 'created_by', 'created_at']

    def validate_items(self, value):
        return clean_lines(value)


class OrderSerializer(serializers.ModelSerializer):
    vendor_name = serializers.CharField(source='vendor.name', read_only=True)
    request_number = serializers.CharField(source='request.number', read_only=True, default='')

    class Meta:
        model = JobWorkOrder
        fields = '__all__'
        read_only_fields = ['number', 'cancelled', 'created_by', 'created_at']

    def validate_items(self, value):
        return clean_lines(value, with_rate=True)

    def validate_request(self, value):
        if value and value.status != 'approved' and not (self.instance and self.instance.request_id == value.id):
            raise serializers.ValidationError('Only an approved request can be ordered.')
        return value

    def to_representation(self, order):
        data = super().to_representation(order)
        rows = totals_of(order)
        data['totals'] = rows
        data['status'] = status_of(order, rows)
        data['order_value'] = round(sum(r['ordered'] * r['rate'] for r in rows), 2)
        data['received_value'] = round(sum(r['received'] * r['rate'] for r in rows), 2)
        data['billed_amount'] = float(sum(b.amount for b in order.bills.all()))
        return data


class MovementSerializer(serializers.ModelSerializer):
    order_number = serializers.CharField(source='order.number', read_only=True)
    vendor_name = serializers.CharField(source='order.vendor.name', read_only=True)
    vendor_address = serializers.CharField(source='order.vendor.address', read_only=True)
    vendor_gstin = serializers.CharField(source='order.vendor.gstin', read_only=True)
    process = serializers.CharField(source='order.process', read_only=True)
    job_reference = serializers.CharField(source='order.job_reference', read_only=True)
    lines = serializers.SerializerMethodField()

    class Meta:
        model = JobWorkMovement
        fields = '__all__'
        read_only_fields = ['number', 'created_by', 'created_at']

    def get_lines(self, move):
        names = {i['line']: i for i in move.order.items}
        return [{**item, 'name': names.get(item['line'], {}).get('name', ''), 'unit': names.get(item['line'], {}).get('unit', '')}
                for item in move.items]

    def validate(self, data):
        order, kind = data['order'], data.get('kind')
        if kind not in ('outward', 'inward'):
            raise serializers.ValidationError({'kind': 'Use outward or inward.'})
        if order.cancelled:
            raise serializers.ValidationError({'order': 'This order is cancelled.'})
        rows = {r['line']: r for r in totals_of(order)}
        items = []
        for item in data.get('items') or []:
            row = rows.get(int(item.get('line') or 0))
            qty, rejected = _qty(item.get('qty')), _qty(item.get('rejected'))
            if kind == 'outward':
                rejected = 0
            if not qty and not rejected:
                continue
            if not row:
                raise serializers.ValidationError({'items': 'Unknown order line.'})
            limit = row['to_send'] if kind == 'outward' else row['with_vendor']
            if qty + rejected > limit + 1e-9:
                what = 'left to send' if kind == 'outward' else 'with the vendor'
                raise serializers.ValidationError({'items': f"Only {limit:g} {row['unit']} of {row['name']} are {what}."})
            items.append({'line': row['line'], 'qty': qty, 'rejected': rejected})
        if not items:
            raise serializers.ValidationError({'items': 'Enter a quantity.'})
        data['items'] = items
        return data


class BillSerializer(serializers.ModelSerializer):
    order_number = serializers.CharField(source='order.number', read_only=True)
    vendor_name = serializers.CharField(source='order.vendor.name', read_only=True)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'), coerce_to_string=False)
    gst_percent = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal('0'), max_value=Decimal('100'),
                                           coerce_to_string=False, required=False)

    class Meta:
        model = JobWorkBill
        fields = '__all__'
        read_only_fields = ['number', 'created_by', 'created_at', 'paid_date']

    def to_representation(self, bill):
        data = super().to_representation(bill)
        gst = (bill.amount * bill.gst_percent / 100).quantize(Decimal('0.01'), ROUND_HALF_UP)
        data['gst_amount'] = float(gst)
        data['total'] = float(bill.amount + gst)
        return data


class _Base(viewsets.ModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = None

    def perform_create(self, serializer):
        serializer.save(created_by=_name(self.request.user))

    def refuse(self, message, code=400):
        return Response({'error': message}, status=code)


class VendorViewSet(_Base):
    queryset = JobWorkVendor.objects.all()
    serializer_class = VendorSerializer
    http_method_names = ['get', 'post', 'patch', 'head', 'options']

    def perform_create(self, serializer):
        serializer.save()


class RequestViewSet(_Base):
    queryset = JobWorkRequest.objects.all()
    serializer_class = RequestSerializer
    http_method_names = ['get', 'post', 'head', 'options']

    def _decide(self, request, status):
        user = request.user
        if not (is_admin(user) or getattr(user, 'role_type', '') == 'department_manager'):
            return self.refuse('Only the admin or the department manager can decide a job work request.', 403)
        wanted = self.get_object()
        if wanted.status != 'pending':
            return self.refuse('This request is already decided.')
        wanted.status, wanted.decided_by = status, _name(user)
        wanted.save(update_fields=['status', 'decided_by'])
        return Response(self.get_serializer(wanted).data)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        return self._decide(request, 'approved')

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        return self._decide(request, 'rejected')


class OrderViewSet(_Base):
    queryset = JobWorkOrder.objects.select_related('vendor', 'request').prefetch_related('movements', 'bills')
    serializer_class = OrderSerializer
    http_method_names = ['get', 'post', 'head', 'options']

    @transaction.atomic
    def perform_create(self, serializer):
        order = serializer.save(created_by=_name(self.request.user))
        if order.request_id:
            JobWorkRequest.objects.filter(id=order.request_id).update(status='ordered')

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        order = self.get_object()
        if order.movements.exists() or order.bills.exists():
            return self.refuse('Material or a bill is already recorded on this order, so it cannot be cancelled.')
        order.cancelled = True
        order.save(update_fields=['cancelled'])
        if order.request_id:
            JobWorkRequest.objects.filter(id=order.request_id).update(status='approved')
        return Response(self.get_serializer(order).data)


class MovementViewSet(_Base):
    serializer_class = MovementSerializer
    http_method_names = ['get', 'post', 'head', 'options']

    def get_queryset(self):
        qs = JobWorkMovement.objects.select_related('order', 'order__vendor')
        kind = self.request.query_params.get('kind')
        return qs.filter(kind=kind) if kind else qs

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        # two people must not send or receive the same pieces
        JobWorkOrder.objects.select_for_update().filter(id=request.data.get('order')).first()
        return super().create(request, *args, **kwargs)


class BillViewSet(_Base):
    queryset = JobWorkBill.objects.select_related('order', 'order__vendor')
    serializer_class = BillSerializer
    http_method_names = ['get', 'post', 'head', 'options']

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order, number = serializer.validated_data['order'], serializer.validated_data['vendor_bill_no']
        if JobWorkBill.objects.filter(order__vendor=order.vendor, vendor_bill_no__iexact=number).exists():
            return self.refuse(f'Bill {number} of {order.vendor.name} is already entered.')
        self.perform_create(serializer)
        return Response(serializer.data, status=201)

    @action(detail=True, methods=['post'])
    def pay(self, request, pk=None):
        if not (is_admin(request.user) or 'account' in (getattr(request.user, 'department_name', '') or '').lower()):
            return self.refuse('Only the admin or Accounts can mark a bill as paid.', 403)
        bill = self.get_object()
        if bill.paid_date:
            return self.refuse('This bill is already marked paid.')
        from django.utils import timezone
        bill.paid_date = timezone.localdate()
        bill.save(update_fields=['paid_date'])
        return Response(self.get_serializer(bill).data)
