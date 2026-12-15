"""
Design files (DXF drawings etc.) kept in the database compressed. Compression is lossless: the download is byte for byte
the file that was uploaded. A DXF is plain text and usually shrinks to a fraction of its size.

New files are packed with zlib: about 15 times faster than lzma for nearly the same size, so a batch of drawings
uploads in seconds. Files stored earlier with lzma are still read: the format is told by the first bytes.
"""
import hashlib
import lzma
import zlib
from urllib.parse import quote

from django.core import signing
from django.http import HttpResponse
from rest_framework import permissions
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import DesignFile

MAX_BYTES = 25 * 1024 * 1024
# shown by the browser with their own type; everything else (svg and html included) is only ever a download
SAFE_TYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'webp': 'image/webp', 'pdf': 'application/pdf'}
SIGNER = signing.Signer(salt='design-file')


# already compressed inside: packing them again only costs time
PACKED_TYPES = {'pdf', 'dwg', 'png', 'jpg', 'jpeg', 'webp', 'gif', 'zip', 'rar', '7z', 'gz', 'xlsx', 'docx', 'pptx'}
XZ_MAGIC = b'\xfd7zXZ\x00'


def store(name, content, design_job_id='', uploaded_by=''):
    packed = content if name.rsplit('.', 1)[-1].lower() in PACKED_TYPES else zlib.compress(content, 6)
    compressed = len(packed) < len(content)          # photos are already compressed; keep those as they are
    return DesignFile.objects.create(
        name=name[:255], design_job_id=design_job_id[:64], size=len(content), stored_size=len(packed if compressed else content),
        sha256=hashlib.sha256(content).hexdigest(), compressed=compressed, data=packed if compressed else content,
        uploaded_by=uploaded_by[:150])


def content_of(record):
    data = bytes(record.data)
    if not record.compressed:
        return data
    return lzma.decompress(data) if data.startswith(XZ_MAGIC) else zlib.decompress(data)


def download_path(record):
    # the key lets an ordinary link or <img> open the file, and cannot be guessed from the id
    return f'/api/design-files/{record.id}/download/?key={SIGNER.signature(record.id)}'


class DesignFileUpload(APIView):
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser]

    def post(self, request):
        upload = request.FILES.get('file')
        if not upload:
            return Response({'error': 'Choose a file.'}, status=400)
        if upload.size > MAX_BYTES:
            return Response({'error': f'{upload.name} is bigger than 25 MB.'}, status=400)
        record = store(upload.name, upload.read(), str(request.data.get('design_job_id') or ''),
                       request.user.get_full_name() or request.user.get_username())
        return Response({'id': record.id, 'name': record.name, 'size': record.size, 'stored_size': record.stored_size,
                         'path': download_path(record)}, status=201)


class DesignFileDownload(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def get(self, request, pk):
        key = request.query_params.get('key', '')
        record = DesignFile.objects.filter(pk=pk).first()
        if not record or not signing.constant_time_compare(key, SIGNER.signature(pk)):
            return Response({'error': 'File not found.'}, status=404)
        extension = record.name.rsplit('.', 1)[-1].lower()
        response = HttpResponse(content_of(record), content_type=SAFE_TYPES.get(extension, 'application/octet-stream'))
        response['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(record.name)}"
        response['X-Content-Type-Options'] = 'nosniff'
        return response
