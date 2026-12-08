"""Expenses of an exhibition (CRM → Exhibitions → an exhibition → Expenses)."""
from decimal import Decimal

from django.db.models import Sum
from rest_framework import permissions, serializers, viewsets

from .models import Exhibition, ExhibitionExpense


class ExhibitionExpenseSerializer(serializers.ModelSerializer):
    exhibition_id = serializers.PrimaryKeyRelatedField(source='exhibition', queryset=Exhibition.objects.all())
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'), coerce_to_string=False)

    class Meta:
        model = ExhibitionExpense
        fields = ['id', 'exhibition_id', 'date', 'category', 'description', 'amount', 'paid_by', 'payment_mode', 'created_by']
        read_only_fields = ['id', 'created_by']


def _store_total(exhibition_id):
    total = ExhibitionExpense.objects.filter(exhibition_id=exhibition_id).aggregate(t=Sum('amount'))['t'] or 0
    Exhibition.objects.filter(pk=exhibition_id).update(actual_expenses=float(total))


class ExhibitionExpenseViewSet(viewsets.ModelViewSet):
    serializer_class = ExhibitionExpenseSerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        qs = ExhibitionExpense.objects.all()
        wanted = self.request.query_params.get('exhibition_id') or self.request.query_params.get('exhibitionId')
        return qs.filter(exhibition_id=wanted) if wanted else qs

    def perform_create(self, serializer):
        user = self.request.user
        expense = serializer.save(created_by=user.get_full_name() or user.get_username())
        _store_total(expense.exhibition_id)

    def perform_update(self, serializer):
        before = serializer.instance.exhibition_id
        expense = serializer.save()
        for exhibition_id in {before, expense.exhibition_id}:
            _store_total(exhibition_id)

    def perform_destroy(self, instance):
        exhibition_id = instance.exhibition_id
        instance.delete()
        _store_total(exhibition_id)
