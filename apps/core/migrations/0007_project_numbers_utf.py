"""New project numbers are UTF-<year>-<3 digits> (UTF-26-001) instead of PRJ-2026-0050.
Projects that already have a number keep it. The counter can be changed on Settings > Numbering."""
from django.db import migrations


def to_utf(apps, schema_editor):
    NumberingSetting = apps.get_model('core', 'NumberingSetting')
    s = NumberingSetting.objects.filter(doc_type='project').first()
    if s is None:
        return  # with no setting the server already numbers new projects UTF-<year>-<3 digits>
    s.prefix, s.digit_count, s.current_number, s.sample_preview = 'UTF-{YY}-', 3, 0, ''
    s.save(update_fields=['prefix', 'digit_count', 'current_number', 'sample_preview'])


class Migration(migrations.Migration):
    dependencies = [('core', '0006_backuprecord_deleted_at_backuprecord_deleted_by_and_more')]
    operations = [migrations.RunPython(to_utf, migrations.RunPython.noop)]
