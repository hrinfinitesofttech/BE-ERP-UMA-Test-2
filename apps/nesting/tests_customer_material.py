from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User

from .models import NestingSheet, NestingWork, StockMovement
from .tests import design


class CustomerMaterialTests(TestCase):
    """Material a customer brings: kept apart in the store, used only for that customer and before company stock."""

    def setUp(self):
        self.boss = User.objects.create(id='ADM', username='boss', role_type='admin')
        self.worker = User.objects.create(id='W1', username='worker', role_type='employee')
        self.other = User.objects.create(id='W2', username='other', role_type='employee')
        design('D1', attachments=[{'name': 'tank.dxf', 'url': '/api/design-files/x/download/', 'size': '1 KB'}])
        self.api = self.client_for(self.worker)

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def sheet(self, **extra):
        body = {'material': 'SS 304', 'thicknessMm': 3, 'lengthMm': 2500, 'widthMm': 1250, 'quantity': 4, **extra}
        res = self.api.post('/api/nesting/sheets/', body, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()

    def external(self, customer='Shital Industry', **extra):
        body = {'projectType': 'external', 'customerName': customer, 'taskName': 'Flange', 'quantity': 5, **extra}
        return self.api.post('/api/nesting/works/', body, format='json')

    def test_customer_sheet_is_marked_and_needs_a_customer(self):
        own = self.sheet(owner='customer', customerName='Shital Industry')
        self.assertEqual((own['owner'], own['customerName']), ('customer', 'Shital Industry'))
        self.assertEqual(self.sheet()['owner'], 'company')
        res = self.api.post('/api/nesting/sheets/', {'material': 'MS', 'thicknessMm': 5, 'quantity': 1, 'owner': 'customer'},
                            format='json')
        self.assertEqual(res.status_code, 400)
        # it can be turned into company stock and back on edit
        edited = self.api.patch(f"/api/nesting/sheets/{own['id']}/", {'owner': 'company'}, format='json').json()
        self.assertEqual((edited['owner'], edited['customerName']), ('company', ''))

    def test_customer_material_first_then_company_stock(self):
        company = self.sheet()
        own = self.sheet(owner='customer', customerName='Shital Industry', quantity=1)
        mild = self.sheet(material='MS', thicknessMm=5)

        # company SS 304 3 mm is refused while the customer's own SS 304 3 mm is in the store
        res = self.external(sheetId=company['id'])
        self.assertEqual(res.status_code, 400)
        self.assertIn(own['sheetNo'], res.json()['error'])
        self.assertFalse(NestingWork.objects.exists())             # nothing half-saved
        # another material comes from company stock as usual
        self.assertEqual(self.external(sheetId=mild['id']).status_code, 201)
        # the customer's sheet is taken, the work goes for approval at once
        res = self.external(sheetId=own['id'])
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.json()['status'], 'requested')
        self.assertEqual(res.json()['uses'][0]['customerName'], 'Shital Industry')
        # used up: now company stock may be used for the same customer
        self.assertEqual(self.external(sheetId=company['id']).status_code, 201)

    def test_customer_sheet_only_for_that_customer(self):
        own = self.sheet(owner='customer', customerName='Shital Industry')
        res = self.external(customer='Gayatri Industries', sheetId=own['id'])
        self.assertEqual(res.status_code, 400)
        self.assertIn('Shital Industry', res.json()['error'])
        # names match without minding case and spaces
        self.assertEqual(self.external(customer='  shital   industry ', sheetId=own['id']).status_code, 201)
        # an internal project of another customer cannot take it either
        res = self.api.post('/api/nesting/works/', {'designJobId': 'D1', 'taskName': 'Side', 'quantity': 1, 'sheetId': own['id']},
                            format='json')
        self.assertEqual(res.status_code, 400)

    def test_take_plate_and_part_start_follow_the_rule(self):
        own = self.sheet(owner='customer', customerName='Customer')          # design D1's customer
        company = self.sheet()
        work = self.api.post('/api/nesting/works/', {'designJobId': 'D1', 'taskName': 'Side', 'quantity': 1}, format='json').json()
        take = lambda sheet: self.api.post(f"/api/nesting/works/{work['id']}/take/", {'sheetId': sheet['id'], 'quantity': 1},
                                           format='json')
        self.assertEqual(take(company).status_code, 400)
        self.assertEqual(take(own).status_code, 200)
        part = self.api.post('/api/nesting/parts/', {'designJobId': 'D1', 'parts': [
            {'partName': 'Base', 'quantity': 1, 'fileName': 'b.dxf', 'fileUrl': '/api/design-files/b/download/'}]},
            format='json').json()
        part_id = (part.get('items') or part.get('parts') or [part])[0]['id']
        res = self.api.post(f'/api/nesting/parts/{part_id}/start/', {'sheetId': company['id'], 'sheets': 1}, format='json')
        self.assertEqual(res.status_code, 400)

    def test_left_over_of_customer_material_stays_theirs(self):
        own = self.sheet(owner='customer', customerName='Shital Industry')
        work = self.external(sheetId=own['id']).json()
        boss = self.client_for(self.boss)
        boss.post(f"/api/nesting/works/{work['id']}/accept/", {'checked': True}, format='json')
        res = self.api.post(f"/api/nesting/works/{work['id']}/done/",
                            {'quantity': 5, 'offcuts': [{'lengthMm': 500, 'widthMm': 400, 'quantity': 1}]}, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        piece = NestingSheet.objects.get(is_offcut=True)
        self.assertEqual(piece.customer_name, 'Shital Industry')

    def test_edit_and_delete_a_work(self):
        res = self.external()
        work = res.json()
        url = f"/api/nesting/works/{work['id']}/"
        changed = self.api.patch(url, {'taskName': 'Big flange', 'quantity': 8, 'customerName': 'Gayatri Industries',
                                       'requiredDate': '2026-12-31', 'remarks': 'urgent'}, format='json')
        self.assertEqual(changed.status_code, 200, changed.content)
        body = changed.json()
        self.assertEqual((body['taskName'], body['quantity'], body['customerName'], body['remarks']),
                         ('Big flange', 8, 'Gayatri Industries', 'urgent'))
        # only the person who asked for it or the approver
        self.assertEqual(self.client_for(self.other).patch(url, {'quantity': 2}, format='json').status_code, 403)
        self.assertEqual(self.client_for(self.other).delete(url).status_code, 403)
        # plates out: put them back before deleting
        own = self.sheet(owner='customer', customerName='Gayatri Industries')
        self.api.post(f"{url}take/", {'sheetId': own['id'], 'quantity': 2}, format='json')
        self.assertEqual(self.api.delete(url).status_code, 400)
        use = NestingWork.objects.get(pk=work['id']).uses.get()
        self.api.post(f'/api/nesting/uses/{use.id}/return/', {'quantity': 2}, format='json')
        self.assertEqual(self.api.delete(url).status_code, 204)
        self.assertFalse(NestingWork.objects.filter(pk=work['id']).exists())
        self.assertEqual(NestingSheet.objects.get(pk=own['id']).quantity, 4)
        self.assertTrue(StockMovement.objects.filter(kind='return').exists())
