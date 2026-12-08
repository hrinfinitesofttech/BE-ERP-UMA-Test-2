"""Nesting -> Cutting Permission."""
from django.db import transaction
from django.utils import timezone
from rest_framework import permissions, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.rbac_permissions import is_admin

from .models import CuttingPermission, NestingJob


def _same_machine(name):
    return CuttingPermission.objects.filter(machine__iexact=name.strip())


def finish_if_all_cut(job, by):
    """When every part of the job is cut the machine is free again."""
    tasks = list(job.tasks.all())
    if tasks and all(t.cut_qty >= t.required_qty for t in tasks):
        CuttingPermission.objects.filter(job=job, status='approved').update(
            status='completed', finished_by=by, finished_at=timezone.now())


class CuttingPermissionSerializer(serializers.ModelSerializer):
    job_id = serializers.PrimaryKeyRelatedField(source='job', queryset=NestingJob.objects.all())
    nesting_number = serializers.CharField(source='job.nesting_number', read_only=True)
    job_number = serializers.CharField(source='job.job_number', read_only=True)
    product_name = serializers.CharField(source='job.product_name', read_only=True)
    customer_name = serializers.CharField(source='job.customer_name', read_only=True)

    class Meta:
        model = CuttingPermission
        fields = ['id', 'job_id', 'nesting_number', 'job_number', 'product_name', 'customer_name', 'machine', 'status',
                  'requested_by', 'requested_at', 'note', 'decided_by', 'decided_at', 'reason', 'finished_by', 'finished_at']
        read_only_fields = ['id', 'status', 'requested_by', 'requested_at', 'decided_by', 'decided_at', 'reason',
                            'finished_by', 'finished_at']


class CuttingPermissionViewSet(viewsets.ModelViewSet):
    serializer_class = CuttingPermissionSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'post', 'head', 'options']

    def get_queryset(self):
        qs = CuttingPermission.objects.select_related('job')
        job = self.request.query_params.get('job_id') or self.request.query_params.get('jobId')
        return qs.filter(job_id=job) if job else qs

    def _name(self):
        user = self.request.user
        return user.get_full_name() or user.get_username()

    def _refuse(self, message, code=400):
        return Response({'error': message}, status=code)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        job = serializer.validated_data['job']
        if CuttingPermission.objects.filter(job=job, status__in=['pending', 'approved']).exists():
            return self._refuse('This job already has a cutting permission request that is open.')
        serializer.save(requested_by=self._name(), machine=serializer.validated_data['machine'].strip())
        from .views import notify
        notify('management', 'Cutting permission needed',
               f'{self._name()} wants to start cutting {job.nesting_number} ({job.product_name}) on '
               f"{serializer.instance.machine}.", '/nesting/cutting-permission', 'approval_request', 'high')
        return Response(serializer.data, status=201)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        if not is_admin(request.user):
            return self._refuse('Only the admin can give permission to start cutting.', 403)
        with transaction.atomic():
            permit = self.get_object()
            if permit.status != 'pending':
                return self._refuse('This request is not waiting for permission any more.')
            busy = _same_machine(permit.machine).filter(status='approved').select_related('job').first()
            if busy:
                return self._refuse(f'{permit.machine} is still cutting {busy.job.nesting_number}. '
                                    'Give permission after that work is finished.')
            permit.status, permit.decided_by, permit.decided_at = 'approved', self._name(), timezone.now()
            permit.save()
        from .views import notify
        notify('nesting', 'Cutting permission given',
               f'{permit.job.nesting_number} may now be cut on {permit.machine}.', f'/nesting/{permit.job_id}', 'success', 'high')
        return Response(self.get_serializer(permit).data)

    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        if not is_admin(request.user):
            return self._refuse('Only the admin can reject a cutting request.', 403)
        permit = self.get_object()
        if permit.status != 'pending':
            return self._refuse('This request is not waiting for permission any more.')
        permit.status, permit.decided_by, permit.decided_at = 'rejected', self._name(), timezone.now()
        permit.reason = str(request.data.get('reason') or '')[:255]
        permit.save()
        return Response(self.get_serializer(permit).data)

    @action(detail=True, methods=['post'])
    def finish(self, request, pk=None):
        permit = self.get_object()
        if permit.status != 'approved':
            return self._refuse('Only a running (approved) cutting can be finished.')
        permit.status, permit.finished_by, permit.finished_at = 'completed', self._name(), timezone.now()
        permit.save()
        return Response(self.get_serializer(permit).data)
