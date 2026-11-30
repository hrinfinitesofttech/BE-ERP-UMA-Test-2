"""Free GST tools: GSTIN / PAN checks, e-invoice and e-way bill files, IRN / e-way bill recording, return files."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from apps.accounting import gst_tools as T, posting
from apps.accounting.models import EWayBill, SalesInvoice
from apps.core.models import CompanySetting
from apps.crm.models import Customer

U = get_user_model()
GOOD = '27AAPFU0939F1ZV'      # sample GSTIN published with the GST rules: its check character is V
TODAY = date(2026, 12, 10)


def gstin_with_state(code, base=GOOD):
    first14 = code + base[2:14]
    return first14 + T.gstin_check_char(first14)


class ValidationTests(APITestCase):
    def test_gstin(self):
        self.assertTrue(T.validate_gstin(GOOD)['valid'])
        self.assertEqual(T.validate_gstin(GOOD)['state'], 'Maharashtra')
        self.assertEqual(T.validate_gstin(GOOD)['panType'], 'Firm / LLP')
        bad = T.validate_gstin('27AAPFU0939F1ZW')            # one wrong check character
        self.assertFalse(bad['valid'])
        self.assertIn('check character', bad['reason'])
        self.assertFalse(T.validate_gstin('27AAPFU0939F1Z')['valid'])
        self.assertFalse(T.validate_gstin('99XX')['valid'])
        self.assertFalse(T.validate_gstin('50AAPFU0939F1ZV')['valid'])      # no such state
        self.assertTrue(T.validate_gstin(gstin_with_state('24'))['valid'])
        self.assertEqual(T.validate_gstin(gstin_with_state('24'))['state'], 'Gujarat')
        self.assertTrue(T.validate_gstin(GOOD.lower())['valid'])             # typed in small letters

    def test_pan(self):
        self.assertTrue(T.validate_pan('AAPFU0939F')['valid'])
        self.assertEqual(T.validate_pan('AAACJ1234F')['type'], 'Company')
        self.assertFalse(T.validate_pan('AAAZJ1234F')['valid'])
        self.assertFalse(T.validate_pan('12345')['valid'])

    def test_endpoint(self):
        c = APIClient()
        c.force_authenticate(U.objects.create_user(username='u', password='x'))
        r = c.get(f'/api/accounting/gst-tools/validate/?gstin={GOOD}&pan=ABCPM1234A').json()
        self.assertTrue(r['gstin']['valid'] and r['pan']['valid'])
        self.assertIn('services.gst.gov.in', r['portalLinks']['gstin'])


class FilesTests(APITestCase):
    def setUp(self):
        posting.seed_master()
        self.admin = U.objects.create_superuser(username='boss', password='x', email='a@b.c')
        self.c = APIClient()
        self.c.force_authenticate(self.admin)
        CompanySetting.objects.all().delete()
        CompanySetting.objects.create(company_name='Uma Techno Fab', gstin=gstin_with_state('24'), address='Plot 48, GIDC Makarpura', city='Vadodara', pincode='390010', state='Gujarat')
        self.buyer = gstin_with_state('24', GOOD)
        Customer.objects.create(id='C1', customer_code='C1', company_name='Shree Ganesh Pharma', gstin=self.buyer, billing_address='GIDC Ankleshwar', city='Ankleshwar',
                                state='Gujarat', pincode='393002')

    def invoice(self, no='INV-1', gstin=None, hsn='8419', status='Approved', rate=1000000, intra=True):
        tax = D(rate) * D('0.18')
        item = {'id': 'i1', 'description': 'SS Reactor 5 KL', 'hsnSac': hsn, 'quantity': 1, 'unit': 'Nos', 'unitPrice': rate, 'taxRate': 18}
        return SalesInvoice.objects.create(id=no, invoice_number=no, invoice_date=TODAY, due_date=TODAY, customer_id='C1', customer_name='Shree Ganesh Pharma',
                                           customer_gstin=self.buyer if gstin is None else gstin, billing_address='GIDC Ankleshwar', items=[item], taxable_amount=rate,
                                           subtotal=rate, cgst_amount=tax / 2 if intra else 0, sgst_amount=tax / 2 if intra else 0, igst_amount=0 if intra else tax,
                                           grand_total=D(rate) + tax, status=status)

    def test_einvoice_json_follows_the_schema(self):
        self.invoice()
        r = self.c.get('/api/accounting/gst-tools/einvoice/INV-1/json/')
        self.assertEqual(r.status_code, 200, r.content)
        j = r.json()
        self.assertEqual(j['Version'], '1.1')
        self.assertEqual((j['DocDtls']['No'], j['DocDtls']['Dt']), ('INV-1', '10/12/2026'))
        self.assertEqual((j['SellerDtls']['Stcd'], j['SellerDtls']['Pin'], j['BuyerDtls']['Pin']), ('24', 390010, 393002))
        it = j['ItemList'][0]
        self.assertEqual((it['HsnCd'], it['Unit'], it['AssAmt'], it['CgstAmt'], it['SgstAmt'], it['IgstAmt'], it['TotItemVal']),
                         ('8419', 'NOS', 1000000.0, 90000.0, 90000.0, 0.0, 1180000.0))
        self.assertEqual((j['ValDtls']['AssVal'], j['ValDtls']['TotInvVal']), (1000000.0, 1180000.0))

    def test_interstate_invoice_uses_igst(self):
        Customer.objects.filter(id='C1').update(state='Maharashtra')
        self.invoice(no='INV-2', gstin=GOOD, intra=False)
        j = self.c.get('/api/accounting/gst-tools/einvoice/INV-2/json/').json()
        self.assertEqual((j['ItemList'][0]['IgstAmt'], j['ItemList'][0]['CgstAmt']), (180000.0, 0.0))

    def test_readiness_lists_what_is_missing(self):
        self.invoice(no='INV-3', hsn='', status='Draft')
        r = self.c.get('/api/accounting/gst-tools/einvoice/INV-3/json/')
        self.assertEqual(r.status_code, 400)
        text = ' '.join(r.json()['problems'])
        self.assertIn('HSN', text)
        self.assertIn('approve', text)
        # a company GSTIN with a wrong check character is caught before upload
        CompanySetting.objects.update(gstin='24AABCU9821R1ZX')
        self.assertIn('Company GSTIN', ' '.join(T.readiness(SalesInvoice.objects.get(pk='INV-3'))))

    def test_list_marks_b2c_as_not_required(self):
        Customer.objects.filter(id='C1').update(gstin='')
        self.invoice(no='INV-4', gstin='')
        rows = self.c.get('/api/accounting/gst-tools/einvoice/?period=2026-12').json()['rows']
        self.assertFalse(rows[0]['required'])

    def test_record_irn_and_bulk(self):
        self.invoice()
        bulk = self.c.get('/api/accounting/gst-tools/einvoice-bulk/?period=2026-12')
        self.assertEqual((bulk.status_code, len(bulk.json())), (200, 1))
        bad = self.c.post('/api/accounting/gst-tools/einvoice/INV-1/record/', {'irn': 'abc'}, format='json')
        self.assertEqual(bad.status_code, 400)
        irn = 'a' * 64
        ok = self.c.post('/api/accounting/gst-tools/einvoice/INV-1/record/', {'irn': irn, 'ackNo': '112010012345678', 'ackDate': '2026-12-10 11:30:00'}, format='json')
        self.assertEqual(ok.status_code, 200, ok.content)
        inv = SalesInvoice.objects.get(pk='INV-1')
        self.assertEqual((inv.irn, inv.einvoice_status, inv.ack_no), (irn, 'Generated', '112010012345678'))
        self.assertEqual(self.c.get('/api/accounting/gst-tools/einvoice-bulk/?period=2026-12').status_code, 400)    # nothing left to upload
        self.assertEqual(self.c.post('/api/accounting/gst-tools/einvoice/INV-1/generate/', {}, format='json').status_code, 400)

    def test_manual_mode_never_calls_a_provider(self):
        self.invoice()
        r = self.c.post('/api/accounting/gst-tools/einvoice/INV-1/generate/', {}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('Manual mode', r.json()['error'])
        self.c.post('/api/accounting/gst-tools/settings/', {'einvoice_mode': 'api', 'provider': 'gstinapi', 'client_secret': 'secret-key'}, format='json')
        s = self.c.get('/api/accounting/gst-tools/settings/').json()
        self.assertTrue(s['hasSecret'])
        self.assertNotIn('secret-key', str(s))          # keys are never sent back
        r = self.c.post('/api/accounting/gst-tools/einvoice/INV-1/generate/', {}, format='json')
        self.assertEqual(r.status_code, 501)            # adapter not installed yet: clear message, nothing is called or charged

    def test_eway_bulk_json_and_record(self):
        self.invoice()
        lst = self.c.get('/api/accounting/gst-tools/eway/?period=2026-12').json()
        self.assertTrue(lst['rows'][0]['required'])
        no_t = self.c.post('/api/accounting/gst-tools/eway/json/', {'invoiceNumbers': ['INV-1'], 'transport': {}}, format='json')
        self.assertEqual(no_t.status_code, 400)
        r = self.c.post('/api/accounting/gst-tools/eway/json/', {'invoiceNumbers': ['INV-1'], 'transport': {'vehicleNo': 'gj 06 ax 4471', 'distanceKm': 40, 'mode': '1'}}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        bill = r.json()['billLists'][0]
        self.assertEqual((bill['docNo'], bill['vehicleNo'], bill['totalValue'], bill['cgstValue'], bill['toPincode'], bill['supplyType'], bill['docType']),
                         ('INV-1', 'GJ06AX4471', 1000000.0, 90000.0, 393002, 'O', 'INV'))
        self.assertEqual(bill['itemList'][0]['hsnCode'], 8419)
        self.assertEqual(self.c.post('/api/accounting/gst-tools/eway/record/', {'invoiceNumber': 'INV-1', 'ewayBillNo': '12345'}, format='json').status_code, 400)
        ok = self.c.post('/api/accounting/gst-tools/eway/record/', {'invoiceNumber': 'INV-1', 'ewayBillNo': '271012345678', 'vehicleNo': 'GJ06AX4471', 'distanceKm': 40,
                                                                    'validUpto': '2026-12-12 23:59:00'}, format='json')
        self.assertEqual(ok.status_code, 201, ok.content)
        self.assertEqual(SalesInvoice.objects.get(pk='INV-1').e_way_bill_number, '271012345678')
        self.assertEqual(EWayBill.objects.get().invoice_number, 'INV-1')
        self.assertEqual(self.c.post('/api/accounting/gst-tools/eway/record/', {'invoiceNumber': 'INV-1', 'ewayBillNo': '271012345678'}, format='json').status_code, 400)
        self.assertEqual(self.c.get('/api/accounting/gst-tools/eway/?period=2026-12').json()['rows'][0]['status'], 'Generated')

    def test_small_invoice_needs_no_eway_bill(self):
        self.invoice(rate=20000)
        self.assertFalse(self.c.get('/api/accounting/gst-tools/eway/?period=2026-12').json()['rows'][0]['required'])

    def test_gstr1_and_gstr3b_files(self):
        self.invoice()
        g1 = self.c.get('/api/accounting/gst-tools/return/gstr1/?period=2026-12').json()
        self.assertEqual((g1['fp'], g1['gstin']), ('122026', gstin_with_state('24')))
        inv = g1['b2b'][0]['inv'][0]
        self.assertEqual((g1['b2b'][0]['ctin'], inv['inum'], inv['idt'], inv['val'], inv['pos']), (self.buyer, 'INV-1', '10-12-2026', 1180000.0, '24'))
        self.assertEqual(inv['itms'][0]['itm_det'], {'txval': 1000000.0, 'rt': 18.0, 'iamt': 0.0, 'camt': 90000.0, 'samt': 90000.0, 'csamt': 0})
        self.assertEqual(g1['hsn']['data'][0]['hsn_sc'], '8419')
        g3 = self.c.get('/api/accounting/gst-tools/return/gstr3b/?period=2026-12').json()
        self.assertEqual((g3['ret_period'], g3['sup_details']['osup_det']['txval'], g3['sup_details']['osup_det']['camt']), ('122026', 1000000.0, 90000.0))

    def test_portal_rules_are_checked_before_upload(self):
        inv = self.invoice(no='0-BAD NO/2026/LONGER-THAN-16', hsn='84199')
        text = ' '.join(T.readiness(inv))
        self.assertIn('not accepted by the portal', text)      # invoice number rules
        self.assertIn('must have 4, 6 or 8 digits', text)       # HSN of 5 digits
        self.assertEqual(T.clean_text('Shree "Ganesh" \ Pharma'), 'Shree Ganesh  Pharma')

    def test_data_check_lists_every_fix(self):
        CompanySetting.objects.update(gstin='24AABCU9821R1ZX')       # the sample GSTIN that ships with the ERP
        Customer.objects.filter(id='C1').update(pincode='', city='')
        self.invoice(hsn='')
        r = self.c.get('/api/accounting/gst-tools/data-check/').json()
        text = ' '.join(i['problem'] for i in r['issues'])
        self.assertFalse(r['ok'])
        for needle in ('GSTIN is not correct', 'Pincode', 'City', 'HSN'):
            self.assertIn(needle, text)
        self.assertTrue(all(i['fixUrl'] for i in r['issues']))
        CompanySetting.objects.update(gstin=gstin_with_state('24'))
        Customer.objects.filter(id='C1').update(pincode='393002', city='Ankleshwar')
        SalesInvoice.objects.filter(pk='INV-1').update(items=[{'description': 'x', 'hsnSac': '8419', 'quantity': 1, 'unit': 'Nos', 'unitPrice': 1000000, 'taxRate': 18}])
        self.assertTrue(self.c.get('/api/accounting/gst-tools/data-check/').json()['ok'])

    def test_wrong_party_gstin_is_not_saved(self):
        r = self.c.post('/api/customers/', {'id': 'C9', 'customerCode': 'C9', 'companyName': 'Test Co', 'gstin': '27AAPFU0939F1ZW'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('GSTIN is not correct', str(r.json()))
        ok = self.c.post('/api/customers/', {'id': 'C9', 'customerCode': 'C9', 'companyName': 'Test Co', 'gstin': GOOD.lower()}, format='json')
        self.assertEqual(ok.status_code, 201, ok.content)
        self.assertEqual(Customer.objects.get(pk='C9').gstin, GOOD)           # saved in capitals

