from django.urls import include, path
from rest_framework.routers import DefaultRouter

from . import cutting, job_work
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
    path('cutting/jobs/', cutting.JobList.as_view()),
    path('cutting/jobs/<int:pk>/', cutting.JobDetail.as_view()),
    path('cutting/jobs/<int:pk>/<str:action>/', cutting.JobAction.as_view()),
    path('cutting/sheets/', cutting.Sheets.as_view()),
    path('cutting/sheets/<int:pk>/', cutting.SheetDetail.as_view()),
    path('cutting/material-requests/', cutting.MaterialRequests.as_view()),
    path('cutting/material-requests/<int:pk>/cancel/', cutting.MaterialRequestCancel.as_view()),
    path('cutting/issues/', cutting.Issues.as_view()),
    path('cutting/issues/<int:pk>/return/', cutting.IssueReturn.as_view()),
    path('cutting/scrap/', cutting.Scraps.as_view()),
    path('cutting/scrap/<int:pk>/dispose/', cutting.ScrapDispose.as_view()),
    path('cutting/dispatches/', cutting.Dispatches.as_view()),
    path('cutting/dispatches/<int:pk>/receive/', cutting.DispatchReceive.as_view()),
    path('cutting/files/<int:pk>/', cutting.FileDetail.as_view()),
    path('cutting/summary/', cutting.Summary.as_view()),
    path('cutting/settings/', cutting.Settings.as_view()),
    path('', include(router.urls)),
]
