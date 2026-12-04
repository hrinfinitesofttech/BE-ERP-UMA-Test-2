"""TaxPro GSP adapter: IRN, duplicate IRN, token renewal, backup servers, cancel and e-way bill by IRN - against a fake TaxPro."""
import json
import urllib.error
from unittest import mock

from django.utils import timezone

from apps.accounting.finance_models import IntegrationSetting
from apps.accounting.integration_providers import TaxProProvider
from apps.accounting.models import EWayBill, SalesInvoice
from rest_framework.test import APITestCase

from apps.accounting import tests_gst_tools as G

IRN = 'a' * 64


def ok(data):
    return 200, json.dumps({'Status': '1', 'Data': json.dumps(data), 'ErrorDetails': None})


def err(code, msg, info=None):
    return 200, json.dumps({'Status': '0', 'Data': None, 'ErrorDetails': [{'ErrorCode': code, 'ErrorMessage': msg}], 'InfoDtls': info})


class FakeTaxPro:
    """Answers like TaxPro. `script` maps a path fragment to a list of answers used in turn."""

    def __init__(self, script=None):
        self.calls = []
        self.script = {k: list(v) for k, v in (script or {}).items()}

    def __call__(self, provider, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        for frag, answers in self.script.items():
            if frag in url and answers:
                a = answers.pop(0)
                if isinstance(a, Exception):
                    raise a
                return a
        if '/auth' in url:
            return ok({'AuthToken': f'TOKEN{len(self.calls)}', 'TokenExpiry': '2099-01-01 10:00:00'})
        if '/Invoice/Cancel' in url:
            return ok({'Irn': body['Irn'], 'CancelDate': '2026-12-10 12:00:00'})
        if '/Invoice/irn/' in url or 'irnbydocdetails' in url:
            return ok({'Irn': IRN, 'AckNo': 182010000000001, 'AckDt': '2026-12-10 11:00:00', 'SignedQRCode': 'QR-OLD', 'Status': 'ACT'})
        if '/Invoice' in url:
            return ok({'Irn': IRN, 'AckNo': 182010000000002, 'AckDt': '2026-12-10 11:30:00', 'SignedQRCode': 'eyJ.QR.sig', 'QrCodeImage': 'iVBOR', 'EwbNo': None})
        if '/ewaybill' in url:
            return ok({'EwbNo': 321000000001, 'EwbDt': '2026-12-10 12:00:00', 'EwbValidTill': '2026-12-11 23:59:00'})
        return 404, '{}'


class TaxProTests(APITestCase):
    invoice = G.FilesTests.invoice

    def setUp(self):
        G.FilesTests.setUp(self)
        self.c.post('/api/accounting/gst-tools/settings/', {'einvoice_mode': 'api', 'eway_mode': 'api', 'provider': 'taxpro', 'client_id': '1600000018', 'client_secret': 'asp-secret',
                                                           'gst_username': 'TaxProEnvPON', 'gst_password': 'abc34*', 'sandbox': True}, format='json')
        self.invoice()

    def run_with(self, fake):
        return mock.patch.object(TaxProProvider, '_http', autospec=True, side_effect=fake)

    def gen(self, **kw):
        return self.c.post('/api/accounting/gst-tools/einvoice/INV-1/generate/', kw, format='json')

    def test_keys_are_never_sent_back(self):
        s = self.c.get('/api/accounting/gst-tools/settings/').json()
        self.assertTrue(s['hasSecret'] and s['hasGstPassword'])
        self.assertNotIn('asp-secret', json.dumps(s))
        self.assertNotIn('abc34*', json.dumps(s))

    def test_missing_keys_give_a_clear_message(self):
        IntegrationSetting.objects.update(gst_password='')
        r = self.gen()
        self.assertEqual(r.status_code, 501)
        self.assertIn('API password', r.json()['error'])

    def test_connection_test_logs_in_only(self):
        fake = FakeTaxPro()
        with self.run_with(fake):
            r = self.c.post('/api/accounting/gst-tools/connection-test/', {}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['gstin'], TaxProProvider.SANDBOX_GSTIN)          # sandbox uses TaxPro's test GSTIN
        self.assertEqual(len(fake.calls), 1)
        method, url, headers, _ = fake.calls[0]
        self.assertTrue(url.startswith('https://gstsandbox.charteredinfo.com/eivital/dec/v1.04/auth?'))
        self.assertEqual((headers['aspid'], headers['user_name'], headers['eInvPwd']), ('1600000018', 'TaxProEnvPON', 'abc34*'))

    def test_generate_irn_saves_irn_ack_and_qr(self):
        fake = FakeTaxPro()
        with self.run_with(fake):
            r = self.gen()
        self.assertEqual(r.status_code, 200, r.content)
        inv = SalesInvoice.objects.get(invoice_number='INV-1')
        self.assertEqual((inv.irn, inv.ack_no, inv.einvoice_status, inv.signed_qr_code, inv.qr_code_image), (IRN, '182010000000002', 'Generated', 'eyJ.QR.sig', 'iVBOR'))
        self.assertEqual(timezone.localtime(inv.ack_date).isoformat()[:16], '2026-12-10T11:30')      # portal time is IST
        sent = fake.calls[1][3]
        self.assertEqual(sent['SellerDtls']['Gstin'], TaxProProvider.SANDBOX_GSTIN)
        self.assertEqual((sent['SellerDtls']['Stcd'], sent['SellerDtls']['Pin']), ('34', 605001))       # matches the sandbox GSTIN
        # the Gujarat buyer is now in another state than the sandbox seller: CGST + SGST are sent as IGST
        self.assertEqual((sent['ValDtls']['CgstVal'], sent['ValDtls']['SgstVal'], sent['ValDtls']['IgstVal']), (0, 0, 180000.0))
        self.assertEqual(sent['ItemList'][0]['IgstAmt'], 180000.0)
        self.assertEqual(SalesInvoice.objects.get(invoice_number='INV-1').cgst_amount, 90000)           # the invoice itself is unchanged
        self.assertEqual(sent['DocDtls']['No'], 'INV-1')
        self.assertIn('AuthToken=TOKEN1', fake.calls[1][1])
        # the session is reused: the second call does not log in again
        with self.run_with(fake):
            self.c.get('/api/accounting/gst-tools/einvoice/INV-1/detail/?refresh=1')
        self.assertEqual(sum('/auth' in c[1] for c in fake.calls), 1)

    def test_duplicate_irn_is_fetched_instead_of_failing(self):
        info = [{'InfCd': 'DUPIRN', 'Desc': {'AckNo': 182010000000001, 'AckDt': '2026-12-10 11:00:00', 'Irn': IRN}}]
        fake = FakeTaxPro({'/eicore/dec/v1.03/Invoice?': [err('2150', 'Duplicate IRN', info)]})
        with self.run_with(fake):
            r = self.gen()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['duplicate'])
        self.assertEqual(SalesInvoice.objects.get(invoice_number='INV-1').irn, IRN)

    def test_expired_token_is_renewed_once(self):
        fake = FakeTaxPro({'/eicore/dec/v1.03/Invoice?': [err('1005', 'Invalid Token')]})
        with self.run_with(fake):
            r = self.gen()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(sum('/auth' in c[1] for c in fake.calls), 2)

    def test_portal_error_is_shown(self):
        fake = FakeTaxPro({'/eicore/dec/v1.03/Invoice?': [err('2172', 'For inter-state transaction, CGST and SGST amounts are not applicable')]})
        with self.run_with(fake):
            r = self.gen()
        self.assertEqual(r.status_code, 502)
        self.assertIn('2172', r.json()['error'])
        self.assertEqual(SalesInvoice.objects.get(invoice_number='INV-1').irn, '')

    def test_live_uses_backup_server_when_primary_is_down(self):
        IntegrationSetting.objects.update(sandbox=False, api_gstin='24AAAAA0000A1Z5')
        fake = FakeTaxPro({'einvapi.charteredinfo.com': [urllib.error.URLError('connection refused')] * 2})
        with self.run_with(fake):
            r = self.gen()
        self.assertEqual(r.status_code, 200, r.content)
        hosts = [c[1].split('/')[2] for c in fake.calls]
        self.assertEqual(hosts[0], 'einvapi.charteredinfo.com')
        self.assertIn('einvapimum1.charteredinfo.com', hosts)
        self.assertNotEqual(fake.calls[-1][3]['SellerDtls']['Gstin'], TaxProProvider.SANDBOX_GSTIN)     # live: the real company GSTIN

    def test_blocked_hosting_explains_itself(self):
        fake = FakeTaxPro({'charteredinfo.com': [urllib.error.URLError('Tunnel connection failed: 403 Forbidden')] * 3})
        with self.run_with(fake):
            r = self.gen()
        self.assertEqual(r.status_code, 502)
        self.assertIn('PythonAnywhere', r.json()['error'])

    def test_eway_bill_by_irn_and_cancel_rules(self):
        fake = FakeTaxPro()
        with self.run_with(fake):
            no_irn = self.c.post('/api/accounting/gst-tools/eway/generate/', {'invoice_number': 'INV-1', 'transport': {'vehicleNo': 'GJ06AX4471', 'distanceKm': 40}}, format='json')
            self.assertEqual(no_irn.status_code, 400)
            self.assertIn('IRN', no_irn.json()['error'])
            self.gen()
            bad = self.c.post('/api/accounting/gst-tools/eway/generate/', {'invoice_number': 'INV-1', 'transport': {'distanceKm': 40}}, format='json')
            self.assertEqual(bad.status_code, 400)
            r = self.c.post('/api/accounting/gst-tools/eway/generate/', {'invoice_number': 'INV-1', 'transport': {'vehicleNo': 'gj 06 ax 4471', 'distanceKm': 40, 'transporterName': 'Shiv Roadways'}}, format='json')
            self.assertEqual(r.status_code, 201, r.content)
            body = fake.calls[-1][3]
            self.assertEqual((body['Irn'], body['VehNo'], body['Distance'], body['TransMode']), (IRN, 'GJ06AX4471', 40, '1'))
            inv = SalesInvoice.objects.get(invoice_number='INV-1')
            self.assertEqual(inv.e_way_bill_number, '321000000001')
            self.assertEqual(EWayBill.objects.get(eway_bill_no='321000000001').vehicle_number, 'GJ06AX4471')
            # an active e-way bill blocks cancelling the IRN
            blocked = self.c.post('/api/accounting/gst-tools/einvoice/INV-1/cancel/', {'reason': '2', 'remark': 'Wrong rate'}, format='json')
            self.assertEqual(blocked.status_code, 400)
            EWayBill.objects.filter(eway_bill_no='321000000001').update(status='Cancelled')
            done = self.c.post('/api/accounting/gst-tools/einvoice/INV-1/cancel/', {'reason': '2', 'remark': 'Wrong rate'}, format='json')
            self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(fake.calls[-1][3], {'Irn': IRN, 'CnlRsn': '2', 'CnlRem': 'Wrong rate'})
        self.assertEqual(SalesInvoice.objects.get(invoice_number='INV-1').einvoice_status, 'Cancelled')

    def test_changing_the_account_forgets_the_session(self):
        IntegrationSetting.objects.update(auth_token='OLD')
        self.c.post('/api/accounting/gst-tools/settings/', {'sandbox': False}, format='json')
        self.assertEqual(IntegrationSetting.load().auth_token, '')
