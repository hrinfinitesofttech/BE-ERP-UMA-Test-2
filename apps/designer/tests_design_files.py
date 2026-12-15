from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase

from apps.authentication.models import User

from .models import DesignFile, DesignJob

DXF = ('  0\r\nSECTION\r\n  2\r\nENTITIES\r\n' + '  0\r\nLINE\r\n 10\r\n100.0\r\n 20\r\n200.0\r\n' * 5000 + '  0\r\nEOF\r\n').encode()
NAME = 'DEMO DXF FILE UTF -26-187 PART NO -1 THK -3MM QTY -1 SS304 TANK.DXF'


class DesignFileTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(User.objects.create_user(username='designer', password='x'))

    def upload(self, name=NAME, content=DXF):
        return self.client.post('/api/design-files/', {'file': SimpleUploadedFile(name, content), 'design_job_id': 'DES-1'},
                                format='multipart')

    def test_stored_small_and_downloaded_unchanged(self):
        response = self.upload()
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(body['size'], len(DXF))
        self.assertLess(body['storedSize'], len(DXF) / 20)
        self.assertEqual(len(bytes(DesignFile.objects.get().data)), body['storedSize'])
        self.client.force_authenticate(None)                       # a plain link works
        download = self.client.get(body['path'])
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, DXF)
        self.assertIn('SS304%20TANK.DXF', download['Content-Disposition'])

    def test_wrong_key_and_anonymous_upload_refused(self):
        path = self.upload().json()['path'].split('?')[0]
        self.assertEqual(self.client.get(path + '?key=wrong').status_code, 404)
        self.client.force_authenticate(None)
        self.assertIn(self.upload().status_code, (401, 403))

    def test_already_compressed_content_is_kept_as_is(self):
        content = bytes(range(256))
        body = self.upload('photo.jpg', content).json()
        self.assertEqual(body['storedSize'], 256)
        self.assertEqual(self.client.get(body['path']).content, content)

    def test_file_stored_earlier_with_lzma_still_downloads(self):
        import lzma
        from .design_files import download_path
        record = DesignFile.objects.create(name='old.dxf', size=len(DXF), stored_size=1, sha256='x', compressed=True,
                                           data=lzma.compress(DXF, preset=6))
        self.assertEqual(self.client.get(download_path(record)).content, DXF)

    def test_pdf_is_not_packed_again(self):
        content = b'%PDF-1.4 ' + b'a' * 5000
        body = self.upload('drawing.pdf', content).json()
        self.assertEqual(body['storedSize'], len(content))
        self.assertEqual(self.client.get(body['path']).content, content)

    def test_job_made_from_planning_can_be_saved(self):
        # the shape the Design Jobs page sends for a job that so far existed only as a planning task
        response = self.client.post('/api/designer/jobs/', {
            'id': 'DES-PRJ-2026-0803-1', 'designJobNumber': 'DES-PRJ-2026-0803-1', 'projectId': 'PRJ-2026-0803',
            'projectNumber': 'PRJ-2026-0803', 'jobNumber': 'PRJ-2026-0803', 'customerId': '', 'customerName': 'jadav durgesh',
            'customerPoNumber': '', 'salesOrderNumber': '', 'productName': 'Process Equipment', 'quantity': 1, 'deliveryDate': '',
            'designManager': 'JENISH PATEL', 'assignedDesigner': 'JENISH PATEL', 'priority': 'high', 'requiredDate': '',
            'startDate': '', 'targetCompletionDate': '', 'status': 'in_progress', 'remarks': '', 'activeRevision': 'REV-00',
            'drawingTitle': 'Design', 'createdDate': '2026-12-08', 'planningTaskId': 'ROW-1',
            'drawingFileName': NAME, 'fileUrl': 'https://example.test/api/design-files/a/download/?key=b',
            'attachments': [{'id': 'ATT-1', 'name': NAME, 'size': '879.7 KB', 'url': 'https://example.test/x'}],
        }, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        job = DesignJob.objects.get()
        self.assertEqual((job.id, job.planning_task_id, job.drawing_file_name), ('DES-PRJ-2026-0803-1', 'ROW-1', NAME))
        self.assertEqual(job.attachments[0]['name'], NAME)
