from django.db import migrations, models
from django.db.models import Q

# The accounts the company named as ERP users (other staff accounts exist only for attendance/wages)
ERP_USERS = [
    'admin', 'hardik.manvar', 'deep.manvar', 'kantilal.manvar', 'pankaj.manvar', 'pankajbhai.manvar',
    'sanjay.manvar', 'sanjaybhai.manvar',
    'uma.crm.sakshipandey', 'uma.crm.akashsiddhu', 'uma.des.jenishpatel', 'uma.des.mihirpatel',
    'uma.nst.sahidsaiyad', 'uma.pur.hemantgohel', 'uma.str.hiteshdantani', 'uma.prd.renishaghera',
    'uma.prd.santoshpandey', 'uma.hr.gayatrisen',
]


def mark(apps, schema_editor):
    User = apps.get_model('authentication', 'User')
    User.objects.filter(
        Q(username__in=ERP_USERS) | Q(is_superuser=True) | Q(role_type__in=['super_admin', 'admin'])
    ).update(erp_login=True)


class Migration(migrations.Migration):
    dependencies = [('authentication', '0006_user_deleted_at_user_deleted_by')]
    operations = [
        migrations.AddField(model_name='user', name='erp_login', field=models.BooleanField(default=False)),
        migrations.RunPython(mark, migrations.RunPython.noop),
    ]
