"""HR letters (offer / joining / experience) and the company rules, as API."""
from datetime import date, datetime

from django.http import HttpResponse
from rest_framework import permissions, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.authentication.models import User
from apps.core.rbac_permissions import is_admin, is_department_manager, is_super_admin
from apps.core.softdelete import SoftDeleteViewSetMixin

from .company_policy import policy_payload
from .letters_pdf import TYPE_TITLES, build_letter
from .models import HRLetter

PREFIX = {'offer': 'OFR', 'joining': 'JOI', 'experience': 'EXP'}


def _company():
    from .payroll_views import _company as company
    return company()


def _next_number(letter_type):
    head = f'{PREFIX[letter_type]}-{date.today().year}-'
    n = HRLetter.all_objects.filter(letter_number__startswith=head).count() + 1
    while HRLetter.all_objects.filter(letter_number=f'{head}{n:04d}').exists():
        n += 1
    return f'{head}{n:04d}'


def _hr(user):
    """Letters are issued by HR / managers / admins."""
    if not user or not user.is_authenticated:
        return False
    if is_super_admin(user) or is_admin(user) or is_department_manager(user):
        return True
    dept = (getattr(user, 'department_name', '') or '').lower()
    return 'hr' in dept or 'human' in dept


class HRLetterSerializer(serializers.ModelSerializer):
    type_label = serializers.SerializerMethodField()

    class Meta:
        model = HRLetter
        fields = '__all__'
        read_only_fields = ['id', 'letter_number', 'created_by', 'created_at']
        extra_kwargs = {'letter_date': {'required': False}, 'employee_name': {'required': False}}

    def get_type_label(self, obj):
        return TYPE_TITLES.get(obj.letter_type, obj.letter_type)

    def validate(self, attrs):
        t = attrs.get('letter_type') or getattr(self.instance, 'letter_type', '')
        if t not in PREFIX:
            raise serializers.ValidationError({'letter_type': 'Choose offer, joining or experience.'})
        eff = attrs.get('effective_date', getattr(self.instance, 'effective_date', None))
        end = attrs.get('end_date', getattr(self.instance, 'end_date', None))
        if t in ('offer', 'joining') and not eff:
            raise serializers.ValidationError({'effective_date': 'Joining / appointment date is required.'})
        if t == 'experience':
            if not eff or not end:
                raise serializers.ValidationError({'effective_date': 'Experience letter needs the from and to dates.'})
            if end < eff:
                raise serializers.ValidationError({'end_date': 'The end date cannot be before the start date.'})
        desig = attrs.get('designation', getattr(self.instance, 'designation', ''))
        if not (desig or '').strip():
            raise serializers.ValidationError({'designation': 'Designation is required.'})
        return attrs


class HRLetterViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = HRLetter.objects.all().order_by('-created_at', '-id')
    serializer_class = HRLetterSerializer
    permission_classes = [permissions.IsAuthenticated]

    def _deny(self, request):
        if not _hr(request.user):
            return Response({'error': 'Only HR and managers can issue or change letters.'}, status=status.HTTP_403_FORBIDDEN)
        return None

    def get_queryset(self):
        qs = super().get_queryset()
        if not _hr(self.request.user):  # an employee sees only their own letters
            qs = qs.filter(employee_id=self.request.user.id)
        p = self.request.query_params
        if p.get('type'):
            qs = qs.filter(letter_type=p['type'])
        emp = p.get('employeeId') or p.get('employee_id')
        if emp:
            qs = qs.filter(employee_id=emp)
        return qs

    def perform_create(self, serializer):
        d = serializer.validated_data
        user = User.objects.filter(id=d.get('employee_id') or '').first()
        extra = {'letter_number': _next_number(d['letter_type']), 'created_by': getattr(self.request.user, 'name', '') or self.request.user.username}
        extra['id'] = extra['letter_number']
        if user:
            if not d.get('employee_name'):
                extra['employee_name'] = user.name
            if not d.get('gender'):
                extra['gender'] = getattr(user, 'gender', '') or ''
            if not d.get('department'):
                extra['department'] = user.department_name or ''
        if not d.get('letter_date'):
            extra['letter_date'] = date.today()
        if not d.get('employee_name') and 'employee_name' not in extra:
            raise serializers.ValidationError({'employee_name': 'Employee name is required.'})
        serializer.save(**extra)

    def create(self, request, *args, **kwargs):
        return self._deny(request) or super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        return self._deny(request) or super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        return self._deny(request) or super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['get'], url_path='pdf')
    def pdf(self, request, pk=None):
        letter = self.get_object()
        resp = HttpResponse(build_letter(letter, _company()), content_type='application/pdf')
        safe = ''.join(c if c.isalnum() else '_' for c in f'{letter.letter_number}_{letter.employee_name}').strip('_')
        resp['Content-Disposition'] = f'attachment; filename="{safe}.pdf"'
        return resp


class CompanyPolicyView(APIView):
    """GET /api/hr/company-policy/: the company's rules & regulations, weekly off, shifts and holiday entitlement."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        data = policy_payload()
        try:
            from .models import Holiday
            year = date.today().year
            entered = {}
            for h in Holiday.objects.filter(is_optional=False, holiday_date__year=year):
                entered[h.holiday_name] = entered.get(h.holiday_name, 0) + 1
            data['holidayYear'] = year
            data['holidaysEntered'] = sum(entered.values())
            data['holidayDatesEntered'] = entered
        except Exception:
            pass
        return Response(data)
