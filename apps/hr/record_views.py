"""Shift roster and full & final settlement: simple records that must be shared by every computer."""
from rest_framework import permissions, serializers, viewsets

from .models import FullFinalSettlement, ShiftRoster
from .views import _is_hr_privileged


class _RecordSerializer(serializers.BaseSerializer):
    def to_representation(self, obj):
        return {**obj.data, 'id': obj.id, 'employee_id': obj.employee_id}

    def to_internal_value(self, data):
        values = dict(data)
        record_id = str(values.pop('id', '') or '').strip()
        employee_id = str(values.pop('employee_id', '') or '').strip()
        if self.instance is None:
            if not record_id or not employee_id:
                raise serializers.ValidationError({'detail': 'id and employeeId are required.'})
            if self.Meta.model.objects.filter(id=record_id).exists():
                raise serializers.ValidationError({'id': 'This record already exists.'})
            return {'id': record_id, 'employee_id': employee_id, 'data': values}
        return {'employee_id': employee_id or self.instance.employee_id, 'data': {**self.instance.data, **values}}

    def create(self, validated_data):
        return self.Meta.model.objects.create(**validated_data)

    def update(self, instance, validated_data):
        for name, value in validated_data.items():
            setattr(instance, name, value)
        instance.save()
        return instance


class ShiftRosterSerializer(_RecordSerializer):
    class Meta:
        model = ShiftRoster


class FullFinalSettlementSerializer(_RecordSerializer):
    class Meta:
        model = FullFinalSettlement


class _HRWrite(permissions.IsAuthenticated):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        return request.method in permissions.SAFE_METHODS or _is_hr_privileged(request.user)


class ShiftRosterViewSet(viewsets.ModelViewSet):
    serializer_class = ShiftRosterSerializer
    permission_classes = [_HRWrite]

    def get_queryset(self):
        qs = ShiftRoster.objects.all()
        return qs if _is_hr_privileged(self.request.user) else qs.filter(employee_id=self.request.user.id)


class FullFinalSettlementViewSet(viewsets.ModelViewSet):
    serializer_class = FullFinalSettlementSerializer
    permission_classes = [_HRWrite]

    def get_queryset(self):
        qs = FullFinalSettlement.objects.all()
        # Salary figures: only HR sees other people's settlements
        return qs if _is_hr_privileged(self.request.user) else qs.filter(employee_id=self.request.user.id)
