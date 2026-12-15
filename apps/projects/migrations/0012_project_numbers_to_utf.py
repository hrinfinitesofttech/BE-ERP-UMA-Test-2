"""
Every project number becomes a UTF number, everywhere in the ERP.

    PRJ-2026-0810 -> UTF-26-810      PRJ-26-0005 -> UTF-26-005      (the number after the year is kept)

The year in the new number is the year of the old one. If two old numbers would give the same UTF number,
the active project keeps it and the other one gets the next free number. The old number is kept on the
project in linked_records['oldProjectNumber'] (searchable, and the browsers use it to update what they
stored). Then every text in every table that names an old number (design jobs "DES-PRJ-2026-0806-1",
BOMs, cutting works, purchase, store, production, accounts, notes, history, saved plans ...) is changed
to the new number. Job numbers (JOB-...) stay as they are.

The project numbering setting then continues after the highest UTF number of the year.
"""
import json
import re

from django.db import migrations, models

OLD = re.compile(r'^PRJ-(\d{2}|\d{4})-(\d+)$')


def utf_number(old):
    m = OLD.match(old or '')
    if not m:
        return None
    return int(m.group(1)[-2:]), int(m.group(2))


def text_fields(model):
    for f in model._meta.concrete_fields:
        if isinstance(f, (models.CharField, models.TextField)) and not f.choices:
            yield f, False
        elif isinstance(f, models.JSONField):
            yield f, True


def forwards(apps, schema_editor):
    Project = apps.get_model('projects', 'ProjectJobMaster')
    projects = list(Project._base_manager.all())
    # active projects first, then the oldest first
    projects.sort(key=lambda p: (not getattr(p, 'is_active', True) or bool(getattr(p, 'deleted_at', None)), p.created_at))

    taken = {}                                   # year -> set of numbers in use
    for p in projects:
        if str(p.project_number or '').upper().startswith('UTF-'):
            m = re.match(r'^UTF-(\d{2})-(\d+)$', p.project_number, re.I)
            if m:
                taken.setdefault(int(m.group(1)), set()).add(int(m.group(2)))

    mapping = {}
    for p in projects:
        for old in {p.project_number, p.id}:
            parts = utf_number(old)
            if not parts or old in mapping:
                continue
            year, n = parts
            used = taken.setdefault(year, set())
            if n in used:
                n = max(used) + 1
            used.add(n)
            mapping[old] = f'UTF-{year:02d}-{n:03d}'
    if not mapping:
        return

    # longest first, so PRJ-2026-0810 is not half-replaced by a shorter number
    olds = sorted(mapping, key=len, reverse=True)
    pattern = re.compile(r'(?<![0-9A-Za-z])(' + '|'.join(re.escape(o) for o in olds) + r')(?![0-9])')

    def swap(value):
        return pattern.sub(lambda m: mapping[m.group(1)], value)

    # models another table points at by a foreign key: their primary key must not change
    referenced = set()
    for model in apps.get_models():
        for f in model._meta.get_fields():
            if getattr(f, 'is_relation', False) and getattr(f, 'related_model', None) and (f.many_to_one or f.one_to_one or f.many_to_many):
                referenced.add(f.related_model._meta.label_lower)

    for model in apps.get_models():
        fields = list(text_fields(model))
        if not fields:
            continue
        pk = model._meta.pk
        for field, is_json in fields:
            if field.primary_key and model._meta.label_lower in referenced:
                continue
            qs = model._base_manager.all()
            if not is_json:
                qs = qs.filter(**{f'{field.attname}__contains': 'PRJ-'})
            for pk_value, value in list(qs.values_list(pk.attname, field.attname)):
                if value in (None, ''):
                    continue
                if is_json:
                    text = json.dumps(value)
                    if 'PRJ-' not in text:
                        continue
                    new = json.loads(swap(text))
                else:
                    new = swap(value)
                    if field.max_length and len(new) > field.max_length:
                        continue
                if new != value:
                    model._base_manager.filter(**{pk.attname: pk_value}).update(**{field.attname: new})

    # keep the old number on the project
    for p in Project._base_manager.all():
        old = next((o for o, n in mapping.items() if n == p.project_number), None)
        if old:
            linked = dict(p.linked_records or {})
            linked['oldProjectNumber'] = old
            Project._base_manager.filter(pk=p.pk).update(linked_records=linked)

    # the next new project continues after the highest UTF number of this year
    Setting = apps.get_model('core', 'NumberingSetting')
    setting = Setting.objects.filter(doc_type='project').first()
    if setting:
        from datetime import date
        yy = date.today().year % 100
        numbers = [int(m.group(1)) for v in Project._base_manager.values_list('project_number', flat=True)
                   for m in [re.match(rf'^UTF-{yy:02d}-(\d+)$', v or '')] if m]
        if numbers:
            setting.current_number = max(max(numbers), setting.current_number if (setting.sample_preview or '').startswith(f'UTF-{yy:02d}-') else 0)
            setting.sample_preview = f'UTF-{yy:02d}-{setting.current_number:0{setting.digit_count or 3}d}'
            setting.save(update_fields=['current_number', 'sample_preview'])


class Migration(migrations.Migration):
    atomic = True

    dependencies = [
        ('projects', '0011_projectplanningrecordstore'),
        ('accounting', '0013_einvoice_api_fields'),
        ('authentication', '0008_user_approver_id'),
        ('core', '0007_project_numbers_utf'),
        ('crm', '0014_po_attachment_to_file_store'),
        ('designer', '0013_jobs_out_of_placeholder_project'),
        ('hr', '0014_wageadvance_wageprofile_wagesettings_wagepayment'),
        ('integration', '0005_approvalitem_deleted_at_approvalitem_deleted_by_and_more'),
        ('maintenance', '0004_amccontract_deleted_at_amccontract_deleted_by_and_more'),
        ('nesting', '0009_design_parts'),
        ('organization', '0003_department_deleted_at_department_deleted_by_and_more'),
        ('production', '0010_productioncompletion_customer_name_and_more'),
        ('purchase', '0007_supplierquotation_approved_by_and_more'),
        ('store', '0010_itempacking'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
