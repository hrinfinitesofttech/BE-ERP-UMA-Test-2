"""
/api/planning-records/  -  the Project Planning records (production plan + task progress) on the server.

The screens send the whole record as they hold it; it is stored and returned unchanged (plain JSON, no key
renaming), so every computer sees the same plan. A task's progress is changed only by its own department
(plan_access): other changes to it are put back and listed in the answer as notAllowed.
"""
from rest_framework import permissions, status, viewsets
from rest_framework.parsers import JSONParser
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from apps.core.softdelete import SoftDeleteViewSetMixin
from .data_reset import last_reset
from .models import ProjectPlanningRecordStore
from .plan_access import guard_plan


def _out(obj):
    d = dict(obj.data or {})
    d['id'] = obj.id
    d.setdefault('planningNumber', obj.planning_number)
    d.setdefault('projectId', obj.project_id)
    d['serverUpdatedAt'] = obj.updated_at.isoformat() if obj.updated_at else ''
    return d


class ProjectPlanningRecordViewSet(SoftDeleteViewSetMixin, viewsets.ViewSet):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [JSONParser]
    renderer_classes = [JSONRenderer]
    queryset = ProjectPlanningRecordStore.objects.all()

    def get_queryset(self):
        return ProjectPlanningRecordStore.objects.all()

    def list(self, request):
        qs = ProjectPlanningRecordStore.objects.all()
        pid = request.query_params.get('projectId') or request.query_params.get('project_id')
        if pid:
            qs = qs.filter(project_id=pid)
        return Response([_out(o) for o in qs])

    def retrieve(self, request, pk=None):
        obj = ProjectPlanningRecordStore.objects.filter(id=pk).first()
        if not obj:
            return Response({'error': 'not found'}, status=404)
        return Response(_out(obj))

    def _save(self, request, pk=None, data=None):
        if data is None:
            data = request.data if isinstance(request.data, dict) else {}
        rid = str(pk or data.get('id') or '').strip()
        if not rid:
            return Response({'error': 'id is required'}, status=400)
        body = {k: v for k, v in data.items() if k != 'serverUpdatedAt'}
        body['id'] = rid
        obj = ProjectPlanningRecordStore.all_objects.filter(id=rid).first()
        created = obj is None
        refused = []
        if not created:
            body, refused = guard_plan(request.user, obj.data or {}, body)
        if created:
            # a browser still holding a plan from before the shop-floor data was cleared must not bring it back
            reset = last_reset()
            made = str(body.get('createdAt') or body.get('created_at') or '')
            if reset and made and made[:19] < reset.strftime('%Y-%m-%dT%H:%M:%S'):
                return Response({'error': 'This plan is from before the data was cleared.'}, status=409)
            obj = ProjectPlanningRecordStore(id=rid)
        obj.data = body
        obj.planning_number = str(body.get('planningNumber') or obj.planning_number or '')
        obj.project_id = str(body.get('projectId') or obj.project_id or '')
        obj.updated_by = getattr(request.user, 'username', '') or ''
        obj.is_active = True
        obj.deleted_at = None
        obj.save()
        out = _out(obj)
        if refused:
            out['notAllowed'] = refused
        return Response(out, status=201 if created else 200)

    def create(self, request):
        return self._save(request)

    def update(self, request, pk=None):
        return self._save(request, pk)

    def partial_update(self, request, pk=None):
        obj = ProjectPlanningRecordStore.objects.filter(id=pk).first()
        merged = dict(obj.data or {}) if obj else {}
        if isinstance(request.data, dict):
            merged.update(request.data)
        return self._save(request, pk, merged)

    def destroy(self, request, pk=None):
        obj = ProjectPlanningRecordStore.objects.filter(id=pk).first()
        if obj:
            obj.delete(user=request.user)   # soft delete: can be restored from Deleted Records
        return Response(status=status.HTTP_204_NO_CONTENT)
