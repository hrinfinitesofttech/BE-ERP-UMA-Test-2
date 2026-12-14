import io

import openpyxl
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User

URL = '/api/boms/parse-excel/'


def xlsx(rows):
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    data = io.BytesIO()
    book.save(data)
    return SimpleUploadedFile('card.xlsx', data.getvalue())


class BOMExcelTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(User.objects.create(id='D1', username='designer'))

    def upload(self, file, status=200):
        response = self.client.post(URL, {'file': file}, format='multipart')
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def test_job_card_with_title_rows(self):
        data = self.upload(xlsx([
            ['UMA TECHNO FAB'], ['Job:', 'JOB-1'], [],
            ['SR. NO', 'DISCRIPTION', 'P.', 'THK', 'SIZE', 'MAT', 'QTY', 'REMARK'],
            [1, 'TANK SHELL', 'b', 5.0, '7868 X 5500 LG', 'SS 316', 2, 'urgent'],
            [2, 'TOP CONE', 'X', '4 THK', '', '', '', ''],
            [3, '', '', 8, '', '', 1, ''],
            [4, 'SIDE FRAME', 'oc + b', 3, '', 'MS', 2, ''],
        ]))
        self.assertEqual(len(data['lines']), 3)
        self.assertEqual(data['lines'][2]['pCode'], 'OC+B')  # several processes on one line
        self.assertEqual(data['lines'][0], {'description': 'TANK SHELL', 'pCode': 'B', 'thk': '5', 'size': '7868 X 5500 LG',
                                            'mat': 'SS 316', 'quantity': 2, 'remarks': 'urgent', 'partNumber': ''})
        self.assertEqual((data['lines'][1]['pCode'], data['lines'][1]['quantity']), ('C', 1))
        self.assertEqual(len(data['warnings']), 3)

    def test_csv_exported_by_the_erp_comes_back(self):
        text = '﻿UMA TECHNO FAB\r\n\r\nSR. NO,BOM CODE,DISCRIPTION,P.,THK,SIZE,MAT,QTY,REMARK\r\n1,"UTF-26-1","FLANGE, BIG","P","8","200 DIA","MS",4,""\r\n'
        line = self.upload(SimpleUploadedFile('bom.csv', text.encode('utf-8')))['lines'][0]
        self.assertEqual((line['partNumber'], line['description'], line['pCode'], line['quantity']), ('UTF-26-1', 'FLANGE, BIG', 'P', 4))

    def test_bad_files_are_refused(self):
        self.assertIn('heading', self.upload(xlsx([['a', 'b']]), 400)['error'])
        self.assertIn('.xlsx', self.upload(SimpleUploadedFile('old.xls', b'x'), 400)['error'])
        self.upload(SimpleUploadedFile('photo.png', b'x'), 400)
        self.upload(SimpleUploadedFile('broken.xlsx', b'not excel'), 400)
