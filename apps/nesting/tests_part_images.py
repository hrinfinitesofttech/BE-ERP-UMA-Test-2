from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User

from .models import NestingWork, PartImage
from .tests import design

FILE = 'https://erp.example/api/design-files/abc/download/?key=k'


class PartImageTests(TestCase):
    """Nesting adds pictures to a part; the approver checks them with the drawing before approving the plate."""

    def setUp(self):
        self.pankaj = User.objects.create(id='P1', username='pankaj', first_name='Pankaj', role_type='admin')
        self.sahid = User.objects.create(id='S1', username='sahid', role_type='employee', approver_id='P1')
        self.api = {u.id: APIClient() for u in (self.pankaj, self.sahid)}
        for u in (self.pankaj, self.sahid):
            self.api[u.id].force_authenticate(u)
        design('D1')
        self.part = self.api['P1'].post('/api/nesting/parts/', {'designJobId': 'D1', 'parts': [
            {'partName': 'Rib', 'quantity': 2, 'material': 'MS', 'thicknessMm': 5, 'fileUrl': '/f1/'}]},
            format='json').json()['items'][0]
        self.sheet = self.api['P1'].post('/api/nesting/sheets/', {'material': 'MS', 'thicknessMm': 5, 'quantity': 5},
                                         format='json').json()

    def add(self, name='photo.png', url=FILE):
        return self.api['S1'].post(f"/api/nesting/parts/{self.part['id']}/images/",
                                   {'fileUrl': url, 'fileName': name, 'fileSize': '20 KB'}, format='json')

    def test_images_are_added_shown_and_checked_before_approval(self):
        res = self.add()
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual([i['fileName'] for i in res.json()['images']], ['photo.png'])
        self.assertEqual(self.add('nest.dxf').status_code, 201)
        self.assertEqual(self.add('layout.pdf').status_code, 201)
        # only pictures / PDF / DXF, and only files kept by the ERP
        self.assertEqual(self.add('run.exe').status_code, 400)
        self.assertEqual(self.add('x.png', 'javascript:alert(1)//api/design-files/').status_code, 400)
        self.assertEqual(self.add('x.png', 'https://other.site/a.png').status_code, 400)

        part = self.api['S1'].get('/api/nesting/parts/').json()['items'][0]
        self.assertEqual(len(part['images']), 3)

        work = self.api['S1'].post('/api/nesting/works/', {'designJobId': 'D1', 'sheetId': self.sheet['id'], 'sheets': 1,
                                                           'parts': [{'partId': self.part['id']}]}, format='json').json()
        # the plate's lines carry the drawing and the images for the approver
        self.assertEqual(len(work['lines'][0]['images']), 3)
        # the approvals box sends the approver to the page to look at them (no quick Accept)
        inbox = [i for i in self.api['P1'].get('/api/approvals-inbox/').json()['items'] if i['type'] == 'nesting']
        self.assertEqual((inbox[0]['approve'], inbox[0]['openUrl']), ('', f"/nesting/cutting?check={work['id']}"))

        accept = f"/api/nesting/works/{work['id']}/accept/"
        self.assertEqual(self.api['P1'].post(accept, {}, format='json').status_code, 400)
        res = self.api['P1'].post(accept, {'checked': True}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()['status'], res.json()['checkedBy']), ('accepted', 'Pankaj'))

        # an image the plate was approved with stays; one added later can be taken off again
        first = PartImage.objects.order_by('id').first()
        self.assertEqual(self.api['S1'].delete(f'/api/nesting/part-images/{first.id}/').status_code, 400)
        later = self.add('after.png').json()['images'][-1]
        self.assertEqual(self.api['S1'].delete(f"/api/nesting/part-images/{later['id']}/").status_code, 204)
        self.assertEqual(PartImage.objects.count(), 3)

    def test_image_can_be_removed_before_approval(self):
        image = self.add().json()['images'][0]
        self.assertEqual(self.api['S1'].delete(f"/api/nesting/part-images/{image['id']}/").status_code, 204)
        self.assertEqual(PartImage.objects.count(), 0)
        self.assertEqual(NestingWork.objects.count(), 0)
