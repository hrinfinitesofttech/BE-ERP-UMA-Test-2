from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.models import User

from .models import Enquiry


class EnquiryProductsTests(TestCase):
    """One enquiry can ask for several products, each with its own quantity and technical specification."""

    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(User.objects.create(id='ADM', username='boss', role_type='admin'))

    def post(self, products, **extra):
        return self.api.post('/api/enquiries/', {'customerName': 'Gopal Snacks', 'products': products, **extra}, format='json')

    def test_several_products_are_kept_and_summed_up(self):
        res = self.post([
            {'name': 'Storage Tank', 'quantity': 2, 'unit': 'Nos', 'specification': 'SS 304, 5 KL'},
            {'name': 'Belt Conveyor', 'quantity': 1, 'specification': '600 mm belt, 10 m'},
            {'name': '', 'quantity': 1, 'specification': ''},          # an empty row left in the form
        ])
        self.assertEqual(res.status_code, 201, res.content)
        e = Enquiry.objects.get()
        self.assertEqual([p['name'] for p in e.products], ['Storage Tank', 'Belt Conveyor'])
        self.assertEqual(e.products[1]['unit'], 'Nos')
        self.assertEqual((e.machine_product, e.quantity), ('Storage Tank, Belt Conveyor', 3))
        self.assertIn('1. Storage Tank × 2 Nos\nSS 304, 5 KL', e.requirement)
        self.assertIn('2. Belt Conveyor × 1 Nos\n600 mm belt, 10 m', e.specification)
        self.assertEqual(res.json()['products'][0]['specification'], 'SS 304, 5 KL')

        # a single product keeps its own specification as the requirement
        one = self.api.patch(f'/api/enquiries/{e.id}/', {'products': [{'name': 'Hopper', 'quantity': 4, 'specification': 'MS 6 mm'}]},
                             format='json')
        self.assertEqual(one.status_code, 200, one.content)
        e.refresh_from_db()
        self.assertEqual((e.machine_product, e.quantity, e.requirement), ('Hopper', 4, 'MS 6 mm'))

    def test_bad_products_are_refused(self):
        self.assertEqual(self.post([{'name': '', 'quantity': 1, 'specification': 'no name'}]).status_code, 400)
        self.assertEqual(self.post([{'name': 'Tank', 'quantity': 0}]).status_code, 400)
        self.assertEqual(self.post('Tank').status_code, 400)

    def test_old_single_product_enquiry_still_works(self):
        res = self.api.post('/api/enquiries/', {'customerName': 'X', 'machineProduct': 'Silo', 'quantity': 1, 'requirement': 'R'}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(Enquiry.objects.get().products, [])
