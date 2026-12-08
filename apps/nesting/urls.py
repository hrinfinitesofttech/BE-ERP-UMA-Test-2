from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import job_work
from .cutting_permission import CuttingPermissionViewSet
from .views import NestingHandoverViewSet, NestingJobViewSet, NestingTaskViewSet, SheetUsageViewSet

router = DefaultRouter()
router.register('jobs', NestingJobViewSet, basename='nesting-job')
router.register('tasks', NestingTaskViewSet, basename='nesting-task')
router.register('handovers', NestingHandoverViewSet, basename='nesting-handover')
router.register('sheet-usage', SheetUsageViewSet, basename='nesting-sheet-usage')
router.register('cutting-permissions', CuttingPermissionViewSet, basename='nesting-cutting-permission')

for name, view in (('vendors', job_work.VendorViewSet), ('requests', job_work.RequestViewSet), ('orders', job_work.OrderViewSet),
                   ('movements', job_work.MovementViewSet), ('bills', job_work.BillViewSet)):
    router.register(f'job-work/{name}', view, basename=f'job-work-{name}')

urlpatterns = [
    path('', include(router.urls)),
]
