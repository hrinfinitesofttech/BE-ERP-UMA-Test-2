"""Design jobs that the server created with its old fixed fallback (project PRJ-2026-0001, customer "Customer",
product "Custom Equipment") are moved to their real project when their number (DES-PRJ-2026-0803-1) or their
note ("From Project Planning (PRJ-2026-0803)") names it. Jobs that name no project are left as they are."""
import re

from django.db import migrations

PLACEHOLDER = 'PRJ-2026-0001'


def project_ref(job_number, remarks):
    m = re.match(r'^DES-(PRJ-\d{4}-\d+)-\d+$', str(job_number or ''))
    if m:
        return m.group(1)
    m = re.search(r'\((PRJ-\d{4}-\d+)\)', str(remarks or ''))
    return m.group(1) if m else ''


def move_jobs(apps, schema_editor):
    DesignJob = apps.get_model('designer', 'DesignJob')
    Project = apps.get_model('projects', 'ProjectJobMaster')
    for job in DesignJob.objects.filter(project_id=PLACEHOLDER):
        ref = project_ref(job.design_job_number, job.remarks) or project_ref(job.id, '')
        prj = (Project.objects.filter(id=ref).first() or Project.objects.filter(project_number=ref).first()) if ref else None
        if not prj:
            continue
        job.project_id = prj.id
        # only the made-up values are replaced; anything a person typed stays
        if not job.job_number:
            job.job_number = prj.job_number
        if job.customer_id in ('', 'CUST-001'):
            job.customer_id = prj.customer_id
        if job.customer_name in ('', 'Customer'):
            job.customer_name = prj.customer_name
        if job.product_name in ('', 'Custom Equipment'):
            job.product_name = prj.product_name
        job.save(update_fields=['project_id', 'job_number', 'customer_id', 'customer_name', 'product_name'])


class Migration(migrations.Migration):
    dependencies = [
        ('designer', '0012_bomtemplate'),
        ('projects', '0011_projectplanningrecordstore'),
    ]

    operations = [migrations.RunPython(move_jobs, migrations.RunPython.noop)]
