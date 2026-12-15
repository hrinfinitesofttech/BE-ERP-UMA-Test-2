from apps.core.amounts import sees_project_amounts
from apps.core.softdelete import SoftDeleteViewSetMixin
import uuid
from datetime import datetime, date, timedelta
from django.db import models
from rest_framework import viewsets, permissions, status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.decorators import action

from apps.core.models import NumberingSetting
from apps.core.rbac_permissions import is_super_admin, is_admin, is_department_manager
from apps.authentication.models import User
from .models import (
    ProjectJobMaster,
    ProjectPlanningStage,
    ProjectMilestone,
    ProjectDocument,
    ProjectTask,
    DepartmentAssignment,
    ProjectIssue,
    ProjectDelay,
    CustomerChangeRequest,
    ProjectCost,
    MasterTask,
)
from .serializers import (
    ProjectJobMasterSerializer,
    ProjectPlanningStageSerializer,
    ProjectMilestoneSerializer,
    ProjectDocumentSerializer,
    ProjectTaskSerializer,
    DepartmentAssignmentSerializer,
    ProjectIssueSerializer,
    ProjectDelaySerializer,
    CustomerChangeRequestSerializer,
    ProjectCostSerializer,
    MasterTaskSerializer,
)

STANDARD_16_STAGE_DEFINITIONS = [
    {'num': 1, 'name': 'Order Confirmation & Kickoff', 'dept': 'crm', 'emp': '', 'desc': 'Sales Order confirmed, commercial terms agreed, customer PO received and internal kickoff.'},
    {'num': 2, 'name': 'Project Creation & Job Allocation', 'dept': 'project', 'emp': '', 'desc': 'Job Number and Project File created. PM, Design lead and Shop supervisor assigned.'},
    {'num': 3, 'name': 'Design CAD 3D & GA Drawings', 'dept': 'designer', 'emp': '', 'desc': 'Mechanical 3D modeling, General Arrangement (GA) drawing and nozzle orientation details.'},
    {'num': 4, 'name': 'Customer Design Approval & Sign-off', 'dept': 'designer', 'emp': '', 'desc': 'GA Drawing submitted to customer engineering for official approval and revision lock.'},
    {'num': 5, 'name': 'BOM Finalization & Indent Release', 'dept': 'designer', 'emp': '', 'desc': 'BOM exploded into raw plates, forgings, pipes, fasteners and bought-out components.'},
    {'num': 6, 'name': 'Material Planning & Stock Reservation', 'dept': 'store', 'emp': '', 'desc': 'Warehouse inventory check, stock reservation, and purchase requisition trigger.'},
    {'num': 7, 'name': 'Purchase Requisitions & Supplier POs', 'dept': 'purchase', 'emp': '', 'desc': 'Supplier quotations, commercial comparison, PO release for steel plates, motors & seals.'},
    {'num': 8, 'name': 'Material Receipt & GRN Inspection', 'dept': 'store', 'emp': '', 'desc': 'Material arrival, Mill Test Certificate (MTC) verification, and GRN inward clearance.'},
    {'num': 9, 'name': 'Production Planning & Routing Card', 'dept': 'production', 'emp': '', 'desc': 'Fabrication bay allocation, CNC cutting plans, welding procedure specification (WPS).'},
    {'num': 10, 'name': 'Raw Material Cutting & Rolling', 'dept': 'production', 'emp': '', 'desc': 'Shell plate CNC plasma cutting, bevelling, and plate rolling machine operation.'},
    {'num': 11, 'name': 'Fabrication, Fit-up & Welding', 'dept': 'production', 'emp': '', 'desc': 'Long-seam and circ-seam SAW/TIG welding, dish end fit-up and nozzle orientation welding.'},
    {'num': 12, 'name': 'Intermediate NDT & Quality Stage Inspection', 'dept': 'production', 'emp': '', 'desc': '100% Radiography Testing (RT), Dye Penetrant (DP) and Ultrasonic Testing (UT) on joints.'},
    {'num': 13, 'name': 'Assembly, Agitator & Drive Integration', 'dept': 'production', 'emp': '', 'desc': 'Internal cooling coils, anchor agitator shaft alignment, mechanical seal and gearbox mounting.'},
    {'num': 14, 'name': 'Hydro Testing, FAT & Customer Inspection', 'dept': 'production', 'emp': '', 'desc': 'Hydrostatic pressure test at 12.5 Bar shell, hold for 4 hours and joint customer inspection.'},
    {'num': 15, 'name': 'Surface Finishing, Painting & Packaging', 'dept': 'production', 'emp': '', 'desc': 'Internal electro-polishing to mirror finish (Ra < 0.4 um), external epoxy primer and PU paint.'},
    {'num': 16, 'name': 'Commercial Invoicing & Dispatch Handover', 'dept': 'accounting', 'emp': '', 'desc': 'Final tax invoice raised, dispatch clearance note issued, transit insurance and truck loading.'},
]


def auto_generate_16_stages(project_id):
    from django.db import transaction
    with transaction.atomic():   # all 16 stages or none: one write, no half-made plan if the database is busy
        return _generate_16_stages(project_id)


def _generate_16_stages(project_id):
    created_stages = []
    for s in STANDARD_16_STAGE_DEFINITIONS:
        stage_id = f"stg-{project_id.lower()}-{s['num']:02d}"
        obj, _ = ProjectPlanningStage.objects.update_or_create(
            id=stage_id,
            defaults={
                'project_id': project_id,
                'stage_number': s['num'],
                'name': s['name'],
                'department': s['dept'],
                'assigned_employee_name': s['emp'],
                'assignees': [{'name': s['emp'], 'department': s['dept']}],
                'status': 'pending',
                'progress': 0,
                'description': s['desc'],
                'planned_duration_days': 7,
            }
        )
        created_stages.append(obj)
    return created_stages


class ProjectJobMasterViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ProjectJobMaster.objects.all().order_by('-created_at', '-id')
    serializer_class = ProjectJobMasterSerializer
    permission_classes = [permissions.IsAuthenticated]

    @action(detail=True, methods=['get'], url_path='profile')
    def profile(self, request, pk=None):
        """Everything about one project (sales, planning, design, cutting, purchase, store, production, dispatch,
        payments, documents still to make, work per department, history). Amounts only for who may see them."""
        from urllib.parse import unquote
        from .profile import build_profile
        ref = unquote(str(pk))
        prj = ProjectJobMaster.objects.filter(models.Q(id=ref) | models.Q(project_number=ref) | models.Q(job_number=ref)).first()
        if not prj:
            return Response({'detail': f'Project {ref} not found.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(build_profile(prj, sees_project_amounts(request)))

    def create(self, request, *args, **kwargs):
        data = request.data.copy()
        p_code = data.get('project_number') or data.get('projectNumber') or data.get('id')
        j_code = data.get('job_number') or data.get('jobNumber')
        so_id = data.get('sales_order_id') or data.get('salesOrderId') or data.get('sales_order_number') or data.get('salesOrderNumber')
        po_num = data.get('customer_po_number') or data.get('customerPoNumber')
        cust_id = data.get('customer_id') or data.get('customerId')
        cust_name = data.get('customer_name') or data.get('customerName')
        prod_name = data.get('product_name') or data.get('productName')

        # Check for existing project to prevent duplicate entries
        existing = None
        if so_id:
            existing = ProjectJobMaster.objects.filter(
                models.Q(sales_order_id=so_id) | models.Q(sales_order_number=so_id)
            ).first()
        if not existing and po_num:
            existing = ProjectJobMaster.objects.filter(customer_po_number=po_num).first()
        if not existing and cust_id and prod_name:
            # Check for existing open project for same customer and product without sales order
            existing = ProjectJobMaster.objects.filter(
                customer_id=cust_id,
                product_name__iexact=prod_name
            ).filter(models.Q(sales_order_id__isnull=True) | models.Q(sales_order_id='') | models.Q(sales_order_id='-')).first()

        if existing:
            # Update existing project rather than creating a duplicate
            if so_id:
                existing.sales_order_id = so_id
                existing.sales_order_number = data.get('sales_order_number') or data.get('salesOrderNumber') or so_id
            if po_num:
                existing.customer_po_number = po_num
            if cust_name:
                existing.customer_name = cust_name
            if data.get('target_delivery_date') or data.get('targetDeliveryDate') or data.get('deliveryDate'):
                existing.target_delivery_date = data.get('target_delivery_date') or data.get('targetDeliveryDate') or data.get('deliveryDate')
            if sees_project_amounts(request) and (data.get('order_value') or data.get('orderValue')):
                try:
                    existing.order_value = float(data.get('order_value') or data.get('orderValue') or 0)
                except (ValueError, TypeError):
                    pass
            if data.get('quantity'):
                try:
                    existing.quantity = int(data.get('quantity'))
                except (ValueError, TypeError):
                    pass
            existing.save()
            return Response(ProjectJobMasterSerializer(existing, context={'request': request}).data, status=status.HTTP_200_OK)

        if not p_code:
            num_setting = NumberingSetting.objects.filter(doc_type='project').first()
            if num_setting:
                p_code = num_setting.generate_next_number(increment=True)
                while ProjectJobMaster.all_objects.filter(id=p_code).exists():
                    p_code = num_setting.generate_next_number(increment=True)
            else:
                # UTF-<year>-<3 digits>: the next number after the highest one of this year
                prefix = f"UTF-{datetime.now().year % 100:02d}-"
                used = [int(v[len(prefix):]) for v in ProjectJobMaster.all_objects.filter(id__startswith=prefix).values_list('id', flat=True)
                        if v[len(prefix):].isdigit()]
                next_num = max(used, default=0) + 1
                p_code = f"{prefix}{next_num:03d}"
                while ProjectJobMaster.all_objects.filter(id=p_code).exists():
                    next_num += 1
                    p_code = f"{prefix}{next_num:03d}"

        if not j_code:
            j_code = p_code.replace('PRJ-', 'JOB-') if 'PRJ-' in p_code else f"JOB-{p_code}"

        data['id'] = data.get('id') or p_code
        data['project_number'] = p_code
        data['job_number'] = j_code
        data['projectNumber'] = p_code
        data['jobNumber'] = j_code
        if not data.get('target_delivery_date') and not data.get('targetDeliveryDate'):
            data['target_delivery_date'] = data.get('deliveryDate') or data.get('delivery_date') or datetime.now().strftime('%Y-%m-%d')
        if not data.get('start_date') and not data.get('startDate'):
            data['start_date'] = datetime.now().strftime('%Y-%m-%d')
        if not data.get('project_manager_name') and not data.get('projectManagerName'):
            data['project_manager_name'] = data.get('projectManager') or ''
        if not data.get('current_status') and not data.get('currentStatus'):
            data['current_status'] = data.get('status') or 'planning'

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        project = serializer.save()

        # Auto-create the 16 Standard Planning Stages!
        auto_generate_16_stages(project.id)

        return Response(ProjectJobMasterSerializer(project, context={'request': request}).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        p_id = instance.id
        from .models import (
            ProjectPlanningStage, ProjectMilestone, ProjectTask,
            DepartmentAssignment, ProjectIssue, ProjectDelay,
            CustomerChangeRequest, ProjectCost, ProjectDocument
        )
        ProjectPlanningStage.objects.filter(project_id=p_id).delete()
        ProjectMilestone.objects.filter(project_id=p_id).delete()
        ProjectTask.objects.filter(project_id=p_id).delete()
        DepartmentAssignment.objects.filter(project_id=p_id).delete()
        ProjectIssue.objects.filter(project_id=p_id).delete()
        ProjectDelay.objects.filter(project_id=p_id).delete()
        CustomerChangeRequest.objects.filter(project_id=p_id).delete()
        ProjectCost.objects.filter(project_id=p_id).delete()
        ProjectDocument.objects.filter(project_id=p_id).delete()
        instance.delete()

    @action(detail=True, methods=['post'], url_path='generate-stages')
    def generate_stages(self, request, pk=None):
        project = self.get_object()
        stages = auto_generate_16_stages(project.id)
        return Response({
            'success': True,
            'message': f'Generated {len(stages)} planning stages for project {project.id}',
            'stages': ProjectPlanningStageSerializer(stages, many=True).data
        })


class ProjectPlanningStageViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ProjectPlanningStage.objects.all().order_by('stage_number')
    serializer_class = ProjectPlanningStageSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        project_id = self.request.query_params.get('projectId') or self.request.query_params.get('project_id')
        if project_id:
            qs = qs.filter(project_id=project_id)
        return qs

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        proj_id = data.get('project_id') or data.get('projectId') or 'PRJ-DEFAULT'
        data['project_id'] = proj_id
        stage_num = int(data.get('stage_number') or data.get('stageNumber') or 1)
        data['stage_number'] = stage_num

        stage_id = data.get('id') or f"stg-{proj_id.lower()}-{stage_num:02d}"
        
        # Check if record already exists by ID or by (project_id, stage_number) to prevent duplicates
        existing = ProjectPlanningStage.objects.filter(id=stage_id).first()
        if not existing:
            existing = ProjectPlanningStage.objects.filter(project_id=proj_id, stage_number=stage_num).first()
            
        if existing:
            serializer = self.get_serializer(existing, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data, status=status.HTTP_200_OK)

        data['id'] = stage_id
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        pk = kwargs.get('pk', '')
        # Delete case-insensitively
        deleted_count, _ = ProjectPlanningStage.objects.filter(id__iexact=pk).delete()
        if deleted_count > 0:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return super().destroy(request, *args, **kwargs)

    @action(detail=False, methods=['post'], url_path='clear-and-reset')
    def clear_and_reset(self, request):
        project_id = request.data.get('projectId') or request.data.get('project_id')
        if not project_id:
            return Response({'error': 'projectId is required'}, status=status.HTTP_400_BAD_REQUEST)
        ProjectPlanningStage.objects.filter(project_id__iexact=project_id).delete()
        stages = auto_generate_16_stages(project_id)
        return Response({
            'success': True,
            'message': f'Reset 16 stages for {project_id}',
            'stages': ProjectPlanningStageSerializer(stages, many=True).data
        })

    @action(detail=False, methods=['post'], url_path='save-project-stages')
    def save_project_stages(self, request):
        project_id = request.data.get('projectId') or request.data.get('project_id')
        if not project_id:
            return Response({'error': 'projectId is required'}, status=status.HTTP_400_BAD_REQUEST)
        stages_data = request.data.get('stages', [])
        # Delete existing stages for this project
        ProjectPlanningStage.objects.filter(project_id__iexact=project_id).delete()
        created_stages = []
        for s in stages_data:
            s_data = s.copy() if hasattr(s, 'copy') else dict(s)
            s_data['project_id'] = project_id
            stage_num = int(s_data.get('stage_number') or s_data.get('stageNumber') or 1)
            s_data['stage_number'] = stage_num
            s_id = s_data.get('id') or f"stg-{project_id.lower()}-{stage_num:02d}"
            s_data['id'] = s_id
            serializer = self.get_serializer(data=s_data)
            if serializer.is_valid():
                obj = serializer.save()
                created_stages.append(obj)
            else:
                obj = ProjectPlanningStage.objects.create(
                    id=s_id,
                    project_id=project_id,
                    stage_number=stage_num,
                    name=s_data.get('name') or s_data.get('stageName') or f'Stage {stage_num}',
                    department=s_data.get('department') or s_data.get('responsibleDepartment') or 'production',
                    assigned_employee_name=s_data.get('assigned_employee_name') or s_data.get('responsibleEmployee') or '',
                    assignees=s_data.get('assignees') or s_data.get('assignedEmployees') or [],
                    status=s_data.get('status') or 'pending',
                    progress=int(s_data.get('progress') or s_data.get('progressPercent') or 0),
                    start_date=s_data.get('start_date') or s_data.get('plannedStart') or '',
                    end_date=s_data.get('end_date') or s_data.get('plannedEnd') or '',
                    description=s_data.get('description') or s_data.get('remarks') or '',
                )
                created_stages.append(obj)
        return Response({
            'success': True,
            'message': f'Saved {len(created_stages)} stages for {project_id}',
            'stages': ProjectPlanningStageSerializer(created_stages, many=True).data
        })

    @action(detail=True, methods=['post'], url_path='complete')
    def mark_completed(self, request, pk=None):
        stage = self.get_object()
        stage.status = 'completed'
        stage.progress = 100
        stage.completed_by = request.data.get('completedBy') or request.data.get('completed_by', 'Current User')
        stage.completion_notes = request.data.get('notes') or request.data.get('completionNotes', '')
        stage.completed_at = datetime.now().strftime('%Y-%m-%d %I:%M %p')
        stage.save()
        return Response(ProjectPlanningStageSerializer(stage).data)


class ProjectMilestoneViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ProjectMilestone.objects.all().order_by('planned_date', 'target_date')
    serializer_class = ProjectMilestoneSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        if not data.get('id'):
            data['id'] = f"MS-{uuid.uuid4().hex[:8]}"
        if 'milestone_name' not in data:
            data['milestone_name'] = data.get('milestoneName') or data.get('title') or 'Milestone Checkpoint'
        if 'title' not in data:
            data['title'] = data['milestone_name']
        if 'project_id' not in data:
            data['project_id'] = data.get('projectId') or 'PRJ-2026-0001'
        if 'project_number' not in data:
            data['project_number'] = data.get('projectNumber') or ''
        if 'job_number' not in data:
            data['job_number'] = data.get('jobNumber') or ''
        if 'planned_date' not in data:
            data['planned_date'] = data.get('plannedDate') or data.get('target_date') or datetime.now().strftime('%Y-%m-%d')
        if 'target_date' not in data:
            data['target_date'] = data['planned_date']
        if 'owner' not in data:
            data['owner'] = data.get('owner') or ''
        if 'status' not in data:
            data['status'] = 'pending'

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProjectTaskViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ProjectTask.objects.all().order_by('-id')
    serializer_class = ProjectTaskSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = ProjectTask.objects.all().order_by('-id')
        if not user or not user.is_authenticated:
            return ProjectTask.objects.none()

        if not (is_super_admin(user) or is_admin(user)):
            if is_department_manager(user):
                dept_name = getattr(user, 'department_name', '')
                if dept_name:
                    qs = qs.filter(department__iexact=dept_name)
                else:
                    qs = qs.filter(assigned_to_id=user.id)
            else:
                qs = qs.filter(assigned_to_id=user.id)

        emp_id = self.request.GET.get('assigned_to_id') or self.request.GET.get('assignedToId')
        dept = self.request.GET.get('department')
        status_val = self.request.GET.get('status')
        project_id = self.request.GET.get('project_id') or self.request.GET.get('projectId')

        if emp_id:
            qs = qs.filter(assigned_to_id=emp_id)
        if dept and dept not in ['ALL', 'all']:
            qs = qs.filter(department__iexact=dept)
        if status_val and status_val not in ['ALL', 'all']:
            qs = qs.filter(status__iexact=status_val)
        if project_id and project_id not in ['ALL', 'all']:
            qs = qs.filter(project_id=project_id)
        return qs

    def create(self, request, *args, **kwargs):
        import uuid
        user = request.user
        if not user or not user.is_authenticated:
            return Response({'error': 'Authentication credentials were not provided.'}, status=status.HTTP_401_UNAUTHORIZED)

        # Only managers, admins, super admins, or users with can_assign_tasks capability can create/assign tasks
        if not (is_super_admin(user) or is_admin(user) or is_department_manager(user) or getattr(user, 'can_assign_tasks', False)):
            return Response({'error': 'You do not have permission to create or assign tasks.'}, status=status.HTTP_403_FORBIDDEN)

        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        if not data.get('id'):
            data['id'] = f"TSK-{uuid.uuid4().hex[:10].upper()}"
        if 'title' not in data:
            data['title'] = data.get('task_name') or data.get('taskName') or 'Department Task'
        if 'project_id' not in data:
            data['project_id'] = data.get('projectId') or ''
        if 'task_number' not in data:
            data['task_number'] = data.get('taskNumber') or f"TSK-2026-{ProjectTask.all_objects.count() + 1:03d}"
        if 'department' not in data:
            data['department'] = data.get('department') or getattr(user, 'department_name', '') or 'General'
        if 'assigned_by_name' not in data:
            data['assigned_by_name'] = user.name or f"{user.first_name} {user.last_name}".strip() or user.username
        if 'assigned_to_name' not in data:
            data['assigned_to_name'] = data.get('assignedTo') or data.get('assigned_to') or ''
        if 'assigned_to_id' not in data:
            data['assigned_to_id'] = data.get('assignedToId') or ''
        if 'due_date' not in data:
            data['due_date'] = data.get('dueDate') or data.get('due_date') or ''
        if 'status' not in data:
            data['status'] = 'Assigned'

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        user = request.user
        data = request.data
        task = self.get_object()

        # Regular employees cannot modify restricted fields (assignees, deadlines, priority)
        if not (is_super_admin(user) or is_admin(user) or is_department_manager(user) or getattr(user, 'can_assign_tasks', False)):
            restricted_modified = any(k in data for k in ['assigned_to_id', 'assignedToId', 'due_date', 'dueDate', 'priority', 'department'])
            if restricted_modified:
                return Response({'error': 'Only authorized managers can modify assignees, deadlines, department, or priority.'}, status=status.HTTP_403_FORBIDDEN)

        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=['post'], url_path='accept')
    def accept_task(self, request, pk=None):
        task = self.get_object()
        user = request.user

        # Task can be accepted by assignee or authorized manager
        if task.assigned_to_id and task.assigned_to_id != user.id and not (is_super_admin(user) or is_admin(user) or is_department_manager(user)):
            return Response({'error': 'You can only accept tasks assigned to you.'}, status=status.HTTP_403_FORBIDDEN)

        task.status = 'Accepted'
        task.save()
        return Response(ProjectTaskSerializer(task).data)

    @action(detail=True, methods=['post'], url_path='start')
    def start_task(self, request, pk=None):
        from datetime import date
        task = self.get_object()
        user = request.user

        if task.assigned_to_id and task.assigned_to_id != user.id and not (is_super_admin(user) or is_admin(user) or is_department_manager(user)):
            return Response({'error': 'You can only start tasks assigned to you.'}, status=status.HTTP_403_FORBIDDEN)

        task.status = 'In Progress'
        if not task.start_date:
            task.start_date = date.today().isoformat()
        if task.progress_percent == 0:
            task.progress_percent = 10
        task.save()
        return Response(ProjectTaskSerializer(task).data)

    @action(detail=True, methods=['patch', 'post'], url_path='progress')
    def update_progress(self, request, pk=None):
        from django.utils import timezone
        task = self.get_object()
        user = request.user

        if task.assigned_to_id and task.assigned_to_id != user.id and not (is_super_admin(user) or is_admin(user) or is_department_manager(user)):
            return Response({'error': 'You can only update progress on tasks assigned to you.'}, status=status.HTTP_403_FORBIDDEN)

        data = request.data
        if 'progress_percent' in data:
            task.progress_percent = int(data['progress_percent'])
        elif 'progressPercent' in data:
            task.progress_percent = int(data['progressPercent'])
        elif 'progress' in data:
            task.progress_percent = int(data['progress'])

        if 'status' in data:
            task.status = data['status']
            if task.status in ['Completed', 'completed']:
                task.progress_percent = 100
                task.completion_date = timezone.now().strftime('%Y-%m-%d')
        if 'actual_hours' in data:
            task.actual_hours = float(data['actual_hours'])
        elif 'actualHours' in data:
            task.actual_hours = float(data['actualHours'])
        if 'checklist' in data:
            task.checklist = data['checklist']
        if 'remarks' in data:
            task.remarks = data['remarks']

        task.save()
        return Response(ProjectTaskSerializer(task).data)

    @action(detail=True, methods=['post'], url_path='submit-for-review')
    def submit_for_review(self, request, pk=None):
        task = self.get_object()
        user = request.user

        if task.assigned_to_id and task.assigned_to_id != user.id and not (is_super_admin(user) or is_admin(user) or is_department_manager(user)):
            return Response({'error': 'You can only submit tasks assigned to you.'}, status=status.HTTP_403_FORBIDDEN)

        task.status = 'Submitted for Review'
        task.progress_percent = 100
        remarks = request.data.get('remarks') or request.data.get('comment') or ''
        if remarks:
            task.remarks = remarks
        task.save()
        return Response(ProjectTaskSerializer(task).data)

    @action(detail=True, methods=['post'], url_path='review')
    def review_task(self, request, pk=None):
        from django.utils import timezone
        task = self.get_object()
        user = request.user

        # Only authorized managers or admins can review
        if not (is_super_admin(user) or is_admin(user) or is_department_manager(user)):
            return Response({'error': 'Only authorized managers can review tasks.'}, status=status.HTTP_403_FORBIDDEN)

        data = request.data
        action_val = data.get('action') or data.get('reviewAction') or 'approve'
        notes = data.get('reviewNotes') or data.get('review_notes') or data.get('feedback') or ''

        if action_val in ['approve', 'complete', 'Approved']:
            task.status = 'Completed'
            task.progress_percent = 100
            task.completion_date = timezone.now().strftime('%Y-%m-%d')
            if notes:
                task.review_notes = notes
        elif action_val in ['request_revision', 'revision_required', 'Revision Required']:
            task.status = 'Revision Required'
            task.review_notes = notes or 'Revision required. Please review manager feedback.'
            # Keep progress at current or adjust
            if task.progress_percent == 100:
                task.progress_percent = 80
        elif action_val in ['hold', 'On Hold']:
            task.status = 'On Hold'
            if notes:
                task.review_notes = notes

        task.save()
        return Response(ProjectTaskSerializer(task).data)

    @action(detail=True, methods=['post'], url_path='hold')
    def hold_task(self, request, pk=None):
        task = self.get_object()
        task.status = 'On Hold'
        task.save()
        return Response(ProjectTaskSerializer(task).data)

    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel_task(self, request, pk=None):
        user = request.user
        if not (is_super_admin(user) or is_admin(user) or is_department_manager(user)):
            return Response({'error': 'Only authorized managers can cancel tasks.'}, status=status.HTTP_403_FORBIDDEN)
        task = self.get_object()
        task.status = 'Cancelled'
        task.save()
        return Response(ProjectTaskSerializer(task).data)

    @action(detail=False, methods=['get'], url_path='metrics')
    def metrics(self, request):
        from datetime import date
        qs = self.get_queryset()
        today_str = date.today().isoformat()

        total = qs.count()
        assigned = qs.filter(status='Assigned').count()
        accepted = qs.filter(status='Accepted').count()
        in_progress = qs.filter(status__in=['In Progress', 'in_progress']).count()
        submitted = qs.filter(status__in=['Submitted for Review', 'submitted_for_review']).count()
        revision = qs.filter(status='Revision Required').count()
        completed = qs.filter(status__in=['Completed', 'completed']).count()
        on_hold = qs.filter(status='On Hold').count()
        cancelled = qs.filter(status='Cancelled').count()
        due_today = qs.filter(due_date=today_str).exclude(status__in=['Completed', 'completed', 'Cancelled']).count()
        overdue = qs.filter(due_date__lt=today_str).exclude(due_date='').exclude(status__in=['Completed', 'completed', 'Cancelled']).count()

        return Response({
            'total': total,
            'assigned': assigned,
            'accepted': accepted,
            'inProgress': in_progress,
            'submittedForReview': submitted,
            'revisionRequired': revision,
            'completed': completed,
            'onHold': on_hold,
            'cancelled': cancelled,
            'dueToday': due_today,
            'overdue': overdue,
        })


class ProjectDocumentViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ProjectDocument.objects.all().order_by('-created_at', '-id')
    serializer_class = ProjectDocumentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        if not data.get('id'):
            data['id'] = f"DOC-{uuid.uuid4().hex[:8]}"
        if 'document_name' not in data:
            data['document_name'] = data.get('documentName') or data.get('name') or 'Project Document'
        if 'project_id' not in data:
            data['project_id'] = data.get('projectId') or 'PRJ-2026-0001'
        if 'job_number' not in data:
            data['job_number'] = data.get('jobNumber') or ''
        if 'type' not in data:
            data['type'] = data.get('docType') or 'Drawing'
        if 'version' not in data:
            data['version'] = data.get('version') or 'v1.0'
        if 'uploaded_by' not in data:
            data['uploaded_by'] = data.get('uploadedBy') or 'Super Admin'
        if 'department' not in data:
            data['department'] = data.get('department') or 'Design'
        if 'file_size' not in data:
            data['file_size'] = data.get('fileSize') or '1.5 MB'
        if 'upload_date' not in data:
            data['upload_date'] = data.get('uploadDate') or datetime.now().strftime('%Y-%m-%d')

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)



class DepartmentAssignmentViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = DepartmentAssignment.objects.all().order_by('-id')
    serializer_class = DepartmentAssignmentSerializer
    permission_classes = [permissions.IsAuthenticated]


class ProjectIssueViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ProjectIssue.objects.all().order_by('-created_date', '-id')
    serializer_class = ProjectIssueSerializer
    permission_classes = [permissions.IsAuthenticated]


class ProjectDelayViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ProjectDelay.objects.all().order_by('-date', '-id')
    serializer_class = ProjectDelaySerializer
    permission_classes = [permissions.IsAuthenticated]


class CustomerChangeRequestViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = CustomerChangeRequest.objects.all().order_by('-created_at', '-id')
    serializer_class = CustomerChangeRequestSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        if not data.get('id'):
            data['id'] = f"CR-{uuid.uuid4().hex[:8]}"
        if 'change_request_no' not in data:
            data['change_request_no'] = data.get('changeRequestNo') or data['id']
        if 'request_no' not in data:
            data['request_no'] = data.get('change_request_no') or data['id']
        if 'project_id' not in data:
            data['project_id'] = data.get('projectId') or 'PRJ-2026-0001'
        if 'project_number' not in data:
            data['project_number'] = data.get('projectNumber') or ''
        if 'job_number' not in data:
            data['job_number'] = data.get('jobNumber') or ''
        if 'customer_name' not in data:
            data['customer_name'] = data.get('customerName') or ''
        if 'requested_by' not in data:
            data['requested_by'] = data.get('requestedBy') or 'Customer Representative'
        if 'title' not in data:
            data['title'] = data.get('changeDescription') or data.get('change_description') or 'Change Request'
        if 'change_description' not in data:
            data['change_description'] = data.get('changeDescription') or data.get('description') or ''
        if 'description' not in data:
            data['description'] = data.get('change_description') or ''
        if 'reason' not in data:
            data['reason'] = data.get('reason') or ''
        if 'design_impact' not in data:
            data['design_impact'] = data.get('designImpact') or ''
        if 'material_impact' not in data:
            data['material_impact'] = data.get('materialImpact') or ''
        if 'cost_impact' not in data:
            data['cost_impact'] = data.get('costImpact') or 0
        if 'timeline_impact_days' not in data:
            data['timeline_impact_days'] = data.get('timelineImpactDays') or 0
        if 'approval_status' not in data:
            data['approval_status'] = data.get('approvalStatus') or 'requested'
        if 'status' not in data:
            data['status'] = data.get('status') or 'pending'
        if 'request_date' not in data:
            data['request_date'] = data.get('requestDate') or datetime.now().strftime('%Y-%m-%d')

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ProjectCostViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ProjectCost.objects.all().order_by('-id')
    serializer_class = ProjectCostSerializer
    permission_classes = [permissions.IsAuthenticated]


class ProjectsDashboardSummaryView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        today = datetime.now().date()
        projects = list(ProjectJobMaster.objects.all())
        tasks = list(ProjectTask.objects.all())
        delays = list(ProjectDelay.objects.all())

        dept_names = ['CRM', 'Design', 'Purchase', 'Store', 'Production', 'QC', 'Maintenance']
        dept_data_map = {d: {'count': 0, 'hours': 0} for d in dept_names}
        for t in tasks:
            d = (getattr(t, 'department', '') or getattr(t, 'assigned_department', '') or '').strip()
            for target in dept_names:
                if target.lower() in d.lower():
                    dept_data_map[target]['count'] += 1
                    dept_data_map[target]['hours'] += int(getattr(t, 'estimated_hours', 0) or getattr(t, 'hours', 0) or 8)
                    break

        department_chart_data = [
            {'name': d, 'count': dept_data_map[d]['count'], 'hours': dept_data_map[d]['hours']}
            for d in dept_names
        ]

        priority_counts = {'low': 0, 'medium': 0, 'high': 0, 'urgent': 0}
        for p in projects:
            pr = (p.priority or 'medium').lower()
            if pr in priority_counts:
                priority_counts[pr] += 1
            else:
                priority_counts['medium'] += 1

        priority_chart_data = [
            {'name': 'Low', 'count': priority_counts['low'], 'fill': '#94A3B8'},
            {'name': 'Medium', 'count': priority_counts['medium'], 'fill': '#3B82F6'},
            {'name': 'High', 'count': priority_counts['high'], 'fill': '#F59E0B'},
            {'name': 'Urgent', 'count': priority_counts['urgent'], 'fill': '#EF4444'},
        ]

        month_keys = []
        month_map = {}
        for i in range(5, -1, -1):
            m = (today.month - i - 1) % 12 + 1
            y = today.year + ((today.month - i - 1) // 12)
            name = date(y, m, 1).strftime('%b %Y')
            key = f"{y}-{m:02d}"
            month_keys.append((key, name))
            month_map[key] = {'month': name, 'count': 0, 'value': 0}

        for p in projects:
            dt = None
            if hasattr(p, 'created_at') and p.created_at:
                dt = p.created_at.date()
            elif p.start_date:
                try:
                    dt = datetime.strptime(str(p.start_date)[:10], '%Y-%m-%d').date()
                except Exception:
                    dt = None
            if dt:
                key = f"{dt.year}-{dt.month:02d}"
                if key in month_map:
                    val = getattr(p, 'order_value', 0) or getattr(p, 'contract_value', 0) or 0
                    month_map[key]['count'] += 1
                    if sees_project_amounts(request):
                        month_map[key]['value'] += round(float(val) / 100000, 1)

        monthly_creation_data = [
            month_map[k] for k, _ in month_keys
        ]

        completion_trend_data = []
        for _, name in month_keys[-5:]:
            m_short = name.split()[0]
            planned_count = 0
            actual_count = 0
            for p in projects:
                target_str = str(getattr(p, 'target_delivery_date', '') or '')
                actual_str = str(getattr(p, 'actual_delivery_date', '') or '')
                st = (getattr(p, 'current_status', '') or getattr(p, 'status', '')).lower()
                try:
                    if target_str:
                        p_dt = datetime.strptime(target_str[:10], '%Y-%m-%d')
                        if p_dt.strftime('%b') == m_short:
                            planned_count += 1
                except Exception:
                    pass
                try:
                    if actual_str and st in ['completed', 'delivered']:
                        a_dt = datetime.strptime(actual_str[:10], '%Y-%m-%d')
                        if a_dt.strftime('%b') == m_short:
                            actual_count += 1
                except Exception:
                    pass
            completion_trend_data.append({
                'month': m_short,
                'planned': planned_count,
                'actual': actual_count,
            })

        delay_reason_map = {}
        for d in delays:
            r = getattr(d, 'delay_reason', None) or getattr(d, 'reason', None) or 'Other Reason'
            days = getattr(d, 'delay_days', 0) or getattr(d, 'delayed_days', 0) or 0
            delay_reason_map[r] = delay_reason_map.get(r, 0) + int(days)

        delay_breakdown_data = [
            {'reason': k, 'days': v} for k, v in delay_reason_map.items()
        ]

        return Response({
            'department_chart_data': department_chart_data,
            'priority_chart_data': priority_chart_data,
            'monthly_creation_data': monthly_creation_data,
            'completion_trend_data': completion_trend_data,
            'delay_breakdown_data': delay_breakdown_data,
            'total_projects_count': len(projects),
            'tasks_count': len(tasks),
            'delays_count': len(delays),
        })


class MasterTaskViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = MasterTask.objects.all()
    serializer_class = MasterTaskSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        qs = super().get_queryset()
        dept = self.request.query_params.get('department')
        if dept:
            qs = qs.filter(department__iexact=dept)
        search = self.request.query_params.get('search')
        if search:
            from django.db.models import Q
            qs = qs.filter(Q(task_name__icontains=search) | Q(task_code__icontains=search) | Q(department__icontains=search))
        return qs.order_by('task_code', 'department', 'task_name')

    def perform_create(self, serializer):
        task_id = self.request.data.get('id')
        if not task_id:
            count = MasterTask.all_objects.count() + 1
            task_id = f"MT-{count:03d}"
        serializer.save(id=task_id)

    @action(detail=False, methods=['post'], url_path='batch')
    def batch_create(self, request):
        items = request.data
        if not isinstance(items, list):
            items = request.data.get('tasks', [])
        if not isinstance(items, list):
            return Response({'error': 'Expected a list of tasks'}, status=status.HTTP_400_BAD_REQUEST)
        created = []
        for item in items:
            task_id = item.get('id')
            if not task_id:
                count = MasterTask.all_objects.count() + 1
                task_id = f"MT-{count:03d}-{uuid.uuid4().hex[:4].upper()}"
            item_data = dict(item)
            item_data['id'] = task_id
            serializer = self.get_serializer(data=item_data)
            if serializer.is_valid():
                serializer.save(id=task_id)
                created.append(serializer.data)
            else:
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        return Response(created, status=status.HTTP_201_CREATED)

