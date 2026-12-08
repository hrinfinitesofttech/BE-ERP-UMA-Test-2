from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from . import stock as STK
from .models import ItemMaster, ScrapEntry


class PacketStockTests(APITestCase):
    """A welding rod bought in 5 kg packets: issue one, 2 kg good and 0.5 kg damaged come back."""

    def setUp(self):
        self.client.force_authenticate(get_user_model().objects.create_superuser(username='boss', password='x', email='a@b.c'))
        self.item = ItemMaster.objects.create(id='I1', item_code='WR-315', item_name='Welding Rod 3.15', category='Consumables',
                                              uom='Kg', unit_cost=100)
        r = self.client.post('/api/store/packings/', {'itemCode': 'wr-315', 'packName': 'Packet', 'packSize': 5}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        STK.move('WR-315', 50, 'GRN', 'GRN-1', item=self.item, by='store')

    def packing(self):
        row = self.client.get('/api/store/packings/').json()[0]
        return row['totalQuantity'], row['sealedPacks'], row['looseQuantity']

    def give_back(self, **line):
        return self.client.post('/api/store/returns/', {
            'materialIssueNumber': 'ISS-1', 'returnedBy': 'Ajay', 'items': [{'itemCode': 'WR-315', **line}]}, format='json')

    def test_partial_return(self):
        self.assertEqual(self.packing(), (50, 10, 0))
        r = self.client.post('/api/store/issues/', {'issueNumber': 'ISS-1', 'issuedTo': 'Ajay', 'jobNumber': 'J-1',
                             'items': [{'itemCode': 'WR-315', 'issuedQuantity': 5}]}, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(self.packing(), (45, 9, 0))
        self.assertEqual(self.give_back(returnQuantity=2, damagedQuantity=0.5, packingStatus='Open').status_code, 201)
        self.assertEqual(self.packing(), (47, 9, 2))                      # damaged 0.5 kg did not come into stock
        self.assertEqual(ScrapEntry.objects.get().quantity, 0.5)
        self.assertEqual(self.give_back(returnQuantity=3).status_code, 400)   # only 2.5 kg are still out
        self.assertEqual(self.give_back(returnQuantity=2.5).status_code, 201)

        # the next issue takes the loose stock first
        self.client.post('/api/store/issues/', {'issueNumber': 'ISS-2', 'issuedTo': 'Vijay',
                         'items': [{'itemCode': 'WR-315', 'issuedQuantity': 3}]}, format='json')
        self.assertEqual(self.packing(), (46.5, 9, 1.5))
