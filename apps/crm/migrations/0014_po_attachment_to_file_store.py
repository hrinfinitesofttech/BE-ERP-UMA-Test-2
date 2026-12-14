"""
Customer PO files were saved inside the record as "data:" text (a 2.4 MB PDF in one PO), so every list of customer
POs carried the whole file to every browser, which kept it in memory and in its 5 MB local storage. Each such file
is moved to the design file store (compressed, as uploads are now) and the PO keeps only the link to it.
"""
import base64
import hashlib
import lzma
import re
from urllib.parse import unquote_to_bytes

from django.db import migrations

EXT = {'application/pdf': 'pdf', 'image/png': 'png', 'image/jpeg': 'jpg', 'image/jpg': 'jpg', 'image/webp': 'webp',
       'image/gif': 'gif'}


def move_files(apps, schema_editor):
    from apps.designer.design_files import SIGNER
    CustomerPO = apps.get_model('crm', 'CustomerPO')
    DesignFile = apps.get_model('designer', 'DesignFile')
    from django.db.models import Q
    for po in CustomerPO.objects.filter(Q(attachment_url__startswith='data:') | Q(po_document_url__startswith='data:')):
        for field in ('attachment_url', 'po_document_url'):
            move_one(po, field, DesignFile, SIGNER)


def move_one(po, field, DesignFile, SIGNER):
    value = getattr(po, field) or ''
    if value.startswith('data:'):
        m = re.match(r'data:([^;,]*)((?:;[^;,]*)*?)(;base64)?,(.*)', value, re.S)
        if not m:
            return
        try:
            raw = base64.b64decode(m.group(4)) if m.group(3) else unquote_to_bytes(m.group(4))
        except Exception:
            return                                     # unreadable: leave the record as it is
        packed = lzma.compress(raw, preset=6)
        compressed = len(packed) < len(raw)
        record = DesignFile.objects.create(
            name=f'{po.po_number or po.id}-{"po" if field == "po_document_url" else "attachment"}.{EXT.get(m.group(1).lower(), "bin")}'[:255],
            design_job_id=f'PO-{po.id}'[:64], size=len(raw), stored_size=len(packed if compressed else raw),
            sha256=hashlib.sha256(raw).hexdigest(), compressed=compressed, data=packed if compressed else raw,
            uploaded_by='system (moved from the PO record)')
        # a path on the API server: the screen puts the server address in front of it
        setattr(po, field, f'/api/design-files/{record.id}/download/?key={SIGNER.signature(record.id)}')
        po.save(update_fields=[field])


class Migration(migrations.Migration):

    dependencies = [
        ('crm', '0013_quotationapproval'),
        ('designer', '0011_designfile'),
    ]

    operations = [
        migrations.RunPython(move_files, migrations.RunPython.noop),
    ]
