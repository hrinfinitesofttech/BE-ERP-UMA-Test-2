"""/api/accounting/gst-tools/...  free GST helpers (see gst_tools.py)."""
import re
from datetime import date, datetime, timedelta

from django.db import IntegrityError
from django.http import JsonResponse
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from . import gst_tools as T, posting
from .finance_models import IntegrationSetting
from .finance_views import FinanceReportView, month_end, parse_date, user_name
from .integration_providers import ProviderError, ProviderNotConnected, get_provider
from .models import EWayBill, SalesInvoice

SKIP = posting.SKIP_STATUSES


def invoices_of(period):
    y, m = int(period[:4]), int(period[5:7])
    return [i for i in SalesInvoice.objects.filter(invoice_date__gte=date(y, m, 1), invoice_date__lte=month_end(period)).order_by('invoice_date', 'id')
            if (i.status or '').lower() not in SKIP]


def raw(data, status=200):
    """Government files must keep their exact key names (itm_det, ret_period ...): skip the ERP's camelCase conversion."""
    return JsonResponse(data, status=status, safe=False)


def _period(request):
    return request.query_params.get('period') or date.today().strftime('%Y-%m')


class ValidateView(APIView):
    """GSTIN / PAN check without any paid service."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        out = {}
        if request.query_params.get('gstin'):
            out['gstin'] = T.validate_gstin(request.query_params['gstin'])
        if request.query_params.get('pan'):
            out['pan'] = T.validate_pan(request.query_params['pan'])
        out['portalLinks'] = {'gstin': 'https://services.gst.gov.in/services/searchtp', 'pan': 'https://eportal.incometax.gov.in/iec/foservices/#/pre-login/verifyYourPAN'}
        return Response(out)


class SettingsView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def data(self):
        s = IntegrationSetting.load()
        return {'einvoiceMode': s.einvoice_mode, 'ewayMode': s.eway_mode, 'provider': s.provider, 'baseUrl': s.base_url, 'clientId': s.client_id,
                'hasSecret': bool(s.client_secret), 'gstUsername': s.gst_username, 'hasGstPassword': bool(s.gst_password), 'sandbox': s.sandbox, 'apiGstin': s.api_gstin,
                'sessionValidTill': s.token_expiry.isoformat() if s.auth_token and s.token_expiry and s.token_expiry > timezone.now() else None,
                'ewayThreshold': float(s.eway_threshold), 'einvoiceTurnoverCr': float(s.einvoice_turnover_cr),
                'einvoiceRequired': float(s.einvoice_turnover_cr) > 5, 'connected': s.provider != 'none' and (s.einvoice_mode == 'api' or s.eway_mode == 'api'),
                'company': T.company()}

    def get(self, request):
        return Response(self.data())

    def post(self, request):
        from apps.core.rbac_permissions import is_department_manager
        if not (is_department_manager(request.user) or request.user.is_superuser):
            return Response({'error': 'Only a manager or admin can change the integration settings.'}, status=403)
        s, d = IntegrationSetting.load(), request.data
        before = (s.provider, s.base_url, s.client_id, s.client_secret, s.gst_username, s.gst_password, s.sandbox, s.api_gstin)
        if 'api_gstin' in d:
            s.api_gstin = str(d['api_gstin'] or '').strip().upper()
        for k in ('einvoice_mode', 'eway_mode', 'provider', 'base_url', 'client_id', 'gst_username'):
            if k in d:
                setattr(s, k, str(d[k] or ''))
        for k in ('client_secret', 'gst_password'):
            if d.get(k):
                setattr(s, k, str(d[k]))    # an empty value keeps the saved secret
        if 'sandbox' in d:
            s.sandbox = bool(d['sandbox'])
        if d.get('eway_threshold') not in (None, ''):
            s.eway_threshold = d['eway_threshold']
        if d.get('einvoice_turnover_cr') not in (None, ''):
            s.einvoice_turnover_cr = d['einvoice_turnover_cr']
        if s.einvoice_mode not in ('manual', 'api') or s.eway_mode not in ('manual', 'api'):
            return Response({'error': 'Mode must be manual or api.'}, status=400)
        if before != (s.provider, s.base_url, s.client_id, s.client_secret, s.gst_username, s.gst_password, s.sandbox, s.api_gstin):
            s.auth_token, s.token_expiry = '', None          # another account: log in again on the next call
        s.save()
        return Response(self.data())


# ----------------------------------------------------------------------------------------------- e-invoice
class EInvoiceListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = _period(request)
        rows = []
        for i in invoices_of(period):
            b = T.buyer_of(i)
            needs = bool(b['gstin'])
            probs = T.readiness(i) if needs and not i.irn else []
            rows.append({'invoiceNo': i.invoice_number, 'date': i.invoice_date.isoformat(), 'customer': i.customer_name, 'gstin': b['gstin'], 'value': float(i.grand_total),
                         'required': needs, 'irn': i.irn, 'ackNo': i.ack_no, 'ackDate': i.ack_date.isoformat() if i.ack_date else None, 'status': i.einvoice_status or ('Not required (no GSTIN)' if not needs else 'Pending'), 'ewayBillNo': i.e_way_bill_number, 'hasQr': bool(i.signed_qr_code),
                         'problems': probs, 'ready': needs and not probs and not i.irn})
        return Response({'period': period, 'rows': rows, 'pending': sum(1 for r in rows if r['required'] and not r['irn']), 'ready': sum(1 for r in rows if r['ready']),
                         'withProblems': sum(1 for r in rows if r['required'] and r['problems']), 'settings': SettingsView().data()})


class EInvoiceJsonView(APIView):
    """GET one invoice's JSON, or ?period= for every ready invoice (bulk upload file for the e-invoice portal)."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, invoice=None):
        if invoice:
            inv = SalesInvoice.objects.filter(invoice_number=invoice).first()
            if not inv:
                return Response({'error': 'Invoice not found.'}, status=404)
            probs = T.readiness(inv)
            if probs and not request.query_params.get('force'):
                return Response({'error': 'The invoice is not ready.', 'problems': probs}, status=400)
            return raw(T.einvoice_payload(inv))
        ready = [i for i in invoices_of(_period(request)) if T.buyer_of(i)['gstin'] and not i.irn and not T.readiness(i)]
        if not ready:
            return Response({'error': 'No invoice is ready for upload in this month.'}, status=400)
        return raw([T.einvoice_payload(i) for i in ready])


class EInvoiceRecordView(APIView):
    """After the portal / GSP returns the IRN: save it on the invoice."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, invoice):
        inv = SalesInvoice.objects.filter(invoice_number=invoice).first()
        if not inv:
            return Response({'error': 'Invoice not found.'}, status=404)
        d = request.data
        if d.get('cancel'):
            inv.einvoice_status = 'Cancelled'
            inv.save()
            return Response({'status': inv.einvoice_status})
        irn = re.sub(r'\s', '', str(d.get('irn') or '')).lower()
        if not re.fullmatch(r'[0-9a-f]{64}', irn):
            return Response({'error': 'IRN is 64 characters (letters a-f and digits).'}, status=400)
        if SalesInvoice.objects.filter(irn=irn).exclude(pk=inv.pk).exists():
            return Response({'error': 'This IRN is already saved on another invoice.'}, status=400)
        inv.irn, inv.ack_no, inv.einvoice_status = irn, str(d.get('ack_no') or d.get('ackNo') or ''), 'Generated'
        ad = d.get('ack_date') or d.get('ackDate')
        if ad:
            try:
                inv.ack_date = datetime.fromisoformat(str(ad)[:19])
                if timezone.is_naive(inv.ack_date):
                    inv.ack_date = timezone.make_aware(inv.ack_date)
            except ValueError:
                return Response({'error': 'Ack date is not a valid date.'}, status=400)
        inv.save()
        return Response({'irn': inv.irn, 'ackNo': inv.ack_no, 'status': inv.einvoice_status})


def _manager(request):
    from apps.core.rbac_permissions import is_department_manager
    return request.user.is_superuser or is_department_manager(request.user)


def _fail(e):
    """Provider / portal refusal -> one readable message for the screen."""
    if isinstance(e, ProviderNotConnected):
        return Response({'error': str(e)}, status=501)
    return Response({'error': f'Portal: {e}', 'code': getattr(e, 'code', '')}, status=502)


def _save_eway(inv, no, valid_upto, t, generated_at=None):
    b = T.buyer_of(inv)
    EWayBill.all_objects.update_or_create(eway_bill_no=no, defaults=dict(
        id=no, invoice_number=inv.invoice_number, invoice_date=inv.invoice_date, customer_id=inv.customer_id, customer_name=inv.customer_name,
        customer_gstin=b['gstin'], delivery_address=b['shipping'] or b['address'], delivery_pincode=b['pincode'], transporter_name=t.get('transporterName', ''),
        transporter_id=t.get('transporterId', ''), vehicle_number=t.get('vehicleNo', ''), distance_km=int(t.get('distanceKm') or 0), consignment_value=inv.grand_total,
        valid_from=generated_at or timezone.now(), valid_upto=valid_upto, status='Active', is_active=True, deleted_at=None))
    inv.e_way_bill_number = no


class EInvoiceGenerateView(APIView):
    """API mode: send the invoice to the provider and save the IRN, Ack No and QR on it. Manual mode explains what to do instead."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, invoice):
        s = IntegrationSetting.load()
        inv = SalesInvoice.objects.filter(invoice_number=invoice).first()
        if not inv:
            return Response({'error': 'Invoice not found.'}, status=404)
        if inv.irn:
            return Response({'error': 'This invoice already has an IRN.'}, status=400)
        if s.einvoice_mode != 'api':
            return Response({'error': 'Manual mode: download the e-invoice JSON, upload it on the e-invoice portal and record the IRN here. (Switch to API mode in API Settings after buying a provider.)'}, status=400)
        probs = T.readiness(inv)
        if probs and not (s.sandbox and request.data.get('force')):
            return Response({'error': 'The invoice is not ready.', 'problems': probs}, status=400)
        try:
            provider = get_provider(s)
            payload = T.einvoice_payload(inv)
            if s.sandbox and hasattr(provider, 'sandbox_payload'):
                payload = provider.sandbox_payload(payload)          # the test account only accepts its own seller
            res = provider.generate_irn(payload)
        except (ProviderNotConnected, ProviderError) as e:
            return _fail(e)
        if not res.get('irn'):
            return Response({'error': 'The provider did not return an IRN.'}, status=502)
        inv.irn, inv.ack_no, inv.ack_date, inv.einvoice_status = res['irn'], res['ackNo'], res['ackDate'], 'Generated'
        inv.signed_qr_code, inv.qr_code_image = res.get('signedQrCode', ''), res.get('qrCodeImage', '')
        if res.get('ewbNo'):
            _save_eway(inv, res['ewbNo'], res.get('ewbValidTill'), {}, res.get('ewbDate'))
        inv.save()
        return Response({'irn': inv.irn, 'ackNo': inv.ack_no, 'ackDate': inv.ack_date.isoformat() if inv.ack_date else None, 'ewayBillNo': inv.e_way_bill_number,
                         'duplicate': res.get('duplicate', False), 'sandbox': s.sandbox})


class EInvoiceCancelView(APIView):
    """Cancel an IRN (allowed by the portal within 24 hours). Reason: 1 duplicate, 2 data entry mistake, 3 order cancelled, 4 other."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, invoice):
        if not _manager(request):
            return Response({'error': 'Only a manager or admin can cancel an e-invoice.'}, status=403)
        s = IntegrationSetting.load()
        inv = SalesInvoice.objects.filter(invoice_number=invoice).first()
        if not inv or not inv.irn:
            return Response({'error': 'This invoice has no IRN.'}, status=404)
        if inv.einvoice_status == 'Cancelled':
            return Response({'error': 'The IRN is already cancelled.'}, status=400)
        reason = str(request.data.get('reason') or '2')
        remark = str(request.data.get('remark') or '').strip() or 'Cancelled'
        if reason not in ('1', '2', '3', '4'):
            return Response({'error': 'Reason must be 1, 2, 3 or 4.'}, status=400)
        if inv.e_way_bill_number and EWayBill.objects.filter(eway_bill_no=inv.e_way_bill_number, status='Active').exists():
            return Response({'error': f'E-way bill {inv.e_way_bill_number} is active on this invoice. Cancel it on ewaybillgst.gov.in first, then mark it cancelled here.'}, status=400)
        if s.einvoice_mode == 'api':
            try:
                get_provider(s).cancel_irn(inv.irn, reason, remark)
            except (ProviderNotConnected, ProviderError) as e:
                return _fail(e)
        inv.einvoice_status = 'Cancelled'
        inv.save()
        return Response({'status': 'Cancelled', 'irn': inv.irn})


class EInvoiceDetailView(APIView):
    """IRN, Ack and QR for printing; ?refresh=1 asks the portal again (API mode)."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, invoice):
        inv = SalesInvoice.objects.filter(invoice_number=invoice).first()
        if not inv or not inv.irn:
            return Response({'error': 'This invoice has no IRN.'}, status=404)
        s = IntegrationSetting.load()
        if request.query_params.get('refresh') and s.einvoice_mode == 'api':
            try:
                res = get_provider(s).get_irn(inv.irn)
            except (ProviderNotConnected, ProviderError) as e:
                return _fail(e)
            inv.signed_qr_code = res.get('signedQrCode') or inv.signed_qr_code
            inv.qr_code_image = res.get('qrCodeImage') or inv.qr_code_image
            inv.save()
        return Response({'invoiceNo': inv.invoice_number, 'irn': inv.irn, 'ackNo': inv.ack_no, 'ackDate': inv.ack_date.isoformat() if inv.ack_date else None,
                         'status': inv.einvoice_status, 'signedQrCode': inv.signed_qr_code, 'qrCodeImage': inv.qr_code_image, 'ewayBillNo': inv.e_way_bill_number})


class ConnectionTestView(APIView):
    """Log in to the provider with the saved keys. Nothing is generated and nothing is charged."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        if not _manager(request):
            return Response({'error': 'Only a manager or admin can test the connection.'}, status=403)
        try:
            return Response(get_provider(IntegrationSetting.load()).test())
        except (ProviderNotConnected, ProviderError) as e:
            return _fail(e)


# ----------------------------------------------------------------------------------------------- e-way bill
class EwayListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = _period(request)
        s = IntegrationSetting.load()
        have = {e.invoice_number: e for e in EWayBill.objects.exclude(invoice_number='')}
        rows = []
        for i in invoices_of(period):
            value = float(i.grand_total)
            required = value > float(s.eway_threshold)
            e = have.get(i.invoice_number) or ({'eway_bill_no': i.e_way_bill_number} if i.e_way_bill_number else None)
            rows.append({'invoiceNo': i.invoice_number, 'date': i.invoice_date.isoformat(), 'customer': i.customer_name, 'value': value, 'required': required, 'irn': i.irn if i.einvoice_status != 'Cancelled' else '',
                         'ewayBillNo': (e.eway_bill_no if hasattr(e, 'eway_bill_no') else e['eway_bill_no']) if e else '', 'validUpto': e.valid_upto.isoformat() if e is not None and getattr(e, 'valid_upto', None) else None,
                         'status': 'Generated' if e else ('Pending' if required else 'Not required (value below limit)')})
        return Response({'period': period, 'threshold': float(s.eway_threshold), 'rows': rows, 'pending': sum(1 for r in rows if r['required'] and not r['ewayBillNo']),
                         'mode': s.eway_mode, 'provider': s.provider,
                         'note': 'The ₹50,000 limit applies to the consignment; several invoices on one vehicle can add up. Some states have a higher limit for movement inside the state - confirm with your CA.'})


class EwayJsonView(APIView):
    """POST {invoiceNumbers: [...], transport: {...}} -> the portal's bulk-upload JSON."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        nos = request.data.get('invoice_numbers') or request.data.get('invoiceNumbers') or []
        t = request.data.get('transport') or {}
        t = {'mode': t.get('mode', '1'), 'distanceKm': t.get('distance_km') or t.get('distanceKm') or '', 'transporterId': t.get('transporter_id') or t.get('transporterId') or '',
             'transporterName': t.get('transporter_name') or t.get('transporterName') or '', 'docNo': t.get('doc_no') or t.get('docNo') or '', 'docDate': t.get('doc_date') or t.get('docDate') or '',
             'vehicleNo': t.get('vehicle_no') or t.get('vehicleNo') or ''}
        bills, problems = [], {}
        for no in nos:
            inv = SalesInvoice.objects.filter(invoice_number=no).first()
            if not inv:
                problems[no] = ['Invoice not found.']
                continue
            p = T.eway_problems(inv, t)
            if p:
                problems[no] = p
            else:
                bills.append(T.eway_payload(inv, t))
        if problems and not bills:
            return Response({'error': 'Nothing is ready.', 'problems': problems}, status=400)
        return raw({'version': '1.0.0621', 'billLists': bills, 'skipped': problems})


def _transport(d):
    t = d.get('transport') or d
    return {'mode': str(t.get('mode') or '1'), 'distanceKm': t.get('distance_km') or t.get('distanceKm') or '', 'transporterId': (t.get('transporter_id') or t.get('transporterId') or '').strip().upper(),
            'transporterName': t.get('transporter_name') or t.get('transporterName') or '', 'docNo': t.get('doc_no') or t.get('docNo') or '',
            'docDate': t.get('doc_date') or t.get('docDate') or '', 'vehicleNo': re.sub(r'\s', '', str(t.get('vehicle_no') or t.get('vehicleNo') or '')).upper()}


class EwayGenerateView(APIView):
    """API mode: e-way bill for an invoice that has an IRN (POST {invoice_number, transport: {...}})."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        s = IntegrationSetting.load()
        if s.eway_mode != 'api':
            return Response({'error': 'Manual mode: download the e-way bill file and upload it on ewaybillgst.gov.in, then record the number. (Switch E-way bill to API in API Settings.)'}, status=400)
        inv = SalesInvoice.objects.filter(invoice_number=request.data.get('invoice_number') or request.data.get('invoiceNumber') or '').first()
        if not inv:
            return Response({'error': 'Invoice not found.'}, status=404)
        if inv.e_way_bill_number:
            return Response({'error': f'E-way bill {inv.e_way_bill_number} is already on this invoice.'}, status=400)
        if not inv.irn or inv.einvoice_status == 'Cancelled':
            return Response({'error': 'Generate the e-invoice (IRN) first: through this API the e-way bill is made from the IRN. Invoices without an IRN (customer without GSTIN) '
                                      'still use the e-way bill file.'}, status=400)
        t = _transport(request.data)
        probs = []
        if not (t['vehicleNo'] or t['transporterId']):
            probs.append('Vehicle number or Transporter ID is needed (one of the two).')
        if t['transporterId'] and not T.validate_gstin(t['transporterId'])['valid'] and not re.fullmatch(r'\d{2}[A-Z0-9]{13}', t['transporterId']):
            probs.append('Transporter ID must be the 15 character GSTIN / TRANSIN of the transporter.')
        if t['vehicleNo'] and not re.fullmatch(r'[A-Z]{2}[0-9A-Z]{2,4}[A-Z]{0,3}[0-9]{1,4}', t['vehicleNo']) and not t['vehicleNo'].startswith('TMP'):
            probs.append(f'Vehicle number {t["vehicleNo"]} does not look right (e.g. GJ06AX4471).')
        try:
            distance = int(float(t['distanceKm'] or 0))
        except ValueError:
            distance = -1
        if distance < 0 or distance > 4000:
            probs.append('Distance must be between 0 and 4000 km (0 = let the portal work it out from the pincodes).')
        if probs:
            return Response({'error': 'The transport details are not complete.', 'problems': probs}, status=400)
        body = {'Irn': inv.irn, 'Distance': distance}
        if t['transporterId']:
            body['TransId'] = t['transporterId']
        if t['transporterName']:
            body['TransName'] = T.clean_text(t['transporterName'])
        if t['vehicleNo']:
            body.update({'TransMode': t['mode'], 'VehNo': t['vehicleNo'], 'VehType': 'R'})
        if t['docNo']:
            body.update({'TransDocNo': t['docNo'][:15], 'TransDocDt': t['docDate'] or T._dmy(timezone.localdate())})
        try:
            res = get_provider(s).generate_eway_by_irn(body)
        except (ProviderNotConnected, ProviderError) as e:
            return _fail(e)
        if not res.get('ewbNo'):
            return Response({'error': 'The provider did not return an e-way bill number.'}, status=502)
        _save_eway(inv, res['ewbNo'], res.get('ewbValidTill'), {**t, 'distanceKm': distance}, res.get('ewbDate'))
        inv.save()
        return Response({'ewayBillNo': res['ewbNo'], 'validUpto': res['ewbValidTill'].isoformat() if res.get('ewbValidTill') else None, 'invoice': inv.invoice_number}, status=201)


class EwayRecordView(APIView):
    """Save the e-way bill number the portal gave (it then shows on the invoice and in the E-Way Bill register)."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        d = request.data
        no = re.sub(r'\D', '', str(d.get('eway_bill_no') or d.get('ewayBillNo') or ''))
        inv_no = d.get('invoice_number') or d.get('invoiceNumber') or ''
        if len(no) != 12:
            return Response({'error': 'An e-way bill number has 12 digits.'}, status=400)
        inv = SalesInvoice.objects.filter(invoice_number=inv_no).first()
        if not inv:
            return Response({'error': 'Invoice not found.'}, status=404)
        if EWayBill.all_objects.filter(eway_bill_no=no).exists():
            return Response({'error': 'This e-way bill number is already recorded.'}, status=400)
        vu = d.get('valid_upto') or d.get('validUpto')
        try:
            valid_upto = datetime.fromisoformat(str(vu)[:19]) if vu else None
            if valid_upto and timezone.is_naive(valid_upto):
                valid_upto = timezone.make_aware(valid_upto)
        except ValueError:
            return Response({'error': 'Valid-upto date is not valid.'}, status=400)
        b = T.buyer_of(inv)
        EWayBill.objects.create(
            id=no, eway_bill_no=no, invoice_number=inv.invoice_number, invoice_date=inv.invoice_date, customer_id=inv.customer_id, customer_name=inv.customer_name,
            customer_gstin=b['gstin'], delivery_address=b['shipping'] or b['address'], delivery_pincode=b['pincode'], transporter_name=d.get('transporter_name') or d.get('transporterName') or '',
            transporter_id=d.get('transporter_id') or d.get('transporterId') or '', vehicle_number=(d.get('vehicle_no') or d.get('vehicleNo') or '').upper(),
            distance_km=int(d.get('distance_km') or d.get('distanceKm') or 0), consignment_value=inv.grand_total, valid_upto=valid_upto, status='Active')
        inv.e_way_bill_number = no
        inv.save()
        return Response({'ewayBillNo': no, 'invoice': inv.invoice_number}, status=201)


# ----------------------------------------------------------------------------------------------- return files
class ReturnJsonView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, kind):
        period = _period(request)
        if kind == 'gstr1':
            return raw(T.gstr1_portal_json(period, invoices_of(period)))
        if kind == 'gstr3b':
            rq = type('R', (), {'query_params': {'period': period}})()
            summary = FinanceReportView().r_gst_summary(rq).data
            return raw(T.gstr3b_portal_json(period, summary))
        return Response({'error': 'Unknown file.'}, status=404)


class DataCheckView(APIView):
    """One list of everything that would make an e-invoice / e-way bill / return fail, with where to fix it."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from apps.crm.models import Customer
        from apps.purchase.models import Supplier
        issues = []

        def add(area, who, problem, fix_url, fix_label):
            issues.append({'area': area, 'who': who, 'problem': problem, 'fixUrl': fix_url, 'fixLabel': fix_label})

        c = T.company()
        cv = T.validate_gstin(c['gstin'])
        if not c['gstin']:
            add('Company', c['name'] or 'Company', 'GSTIN is not set.', '/accounting/closing', 'Audit & Closing → Approval Limits & Policy')
        elif not cv['valid']:
            add('Company', c['gstin'], f'GSTIN is not correct: {cv["reason"]} (the ERP still holds the sample GSTIN until you enter the real one).', '/accounting/closing', 'Audit & Closing → Approval Limits & Policy')
        if c['gstin'] and cv['valid'] and not c['pan']:
            add('Company', c['name'], 'Company PAN is not set.', '/accounting/closing', 'Audit & Closing → Approval Limits & Policy')
        for k, label in (('address', 'address'), ('city', 'city'), ('pincode', 'pincode')):
            if not (c[k] or '').strip():
                add('Company', c['name'], f'Company {label} is missing.', '/settings/company', 'Settings → Company profile')
        if c['pincode'] and T._clean_pin(c['pincode']) is None:
            add('Company', c['name'], 'Company pincode must be 6 digits.', '/settings/company', 'Settings → Company profile')

        for cu in Customer.objects.all():
            g = (cu.gstin or '').strip()
            if g:
                v = T.validate_gstin(g)
                if not v['valid']:
                    add('Customer', cu.company_name, f'GSTIN {g}: {v["reason"]}', f'/crm/customers/{cu.pk}/edit', 'Edit customer')
                if T._clean_pin(cu.pincode) is None:
                    add('Customer', cu.company_name, 'Pincode (6 digits) is missing - needed for e-invoice and e-way bill.', f'/crm/customers/{cu.pk}/edit', 'Edit customer')
                if len((cu.city or '').strip()) < 3:
                    add('Customer', cu.company_name, 'City / place (at least 3 letters) is missing.', f'/crm/customers/{cu.pk}/edit', 'Edit customer')
                if not (cu.billing_address or '').strip():
                    add('Customer', cu.company_name, 'Billing address is missing.', f'/crm/customers/{cu.pk}/edit', 'Edit customer')
            if (cu.pan or '').strip() and not T.validate_pan(cu.pan)['valid']:
                add('Customer', cu.company_name, f'PAN {cu.pan} is not correct.', f'/crm/customers/{cu.pk}/edit', 'Edit customer')

        for su in Supplier.objects.all():
            g = (su.gstin or '').strip()
            if g and not T.validate_gstin(g)['valid']:
                add('Supplier', su.name, f'GSTIN {g}: {T.validate_gstin(g)["reason"]}', f'/purchase/suppliers/{su.pk}/edit', 'Edit supplier')
            if (su.pan or '').strip() and not T.validate_pan(su.pan)['valid']:
                add('Supplier', su.name, f'PAN {su.pan} is not correct.', f'/purchase/suppliers/{su.pk}/edit', 'Edit supplier')

        for inv in SalesInvoice.objects.exclude(status__in=['Draft', 'Cancelled']).order_by('-invoice_date')[:300]:
            if inv.irn:
                continue
            for pr in T.readiness(inv):
                if 'Company ' in pr or 'Customer has no GSTIN' in pr:
                    continue          # already listed above / not an error
                add('Invoice', inv.invoice_number, pr, '/accounting/sales-invoices', 'Open sales invoices')
        return Response({'issues': issues, 'count': len(issues), 'ok': not issues,
                         'summary': {a: sum(1 for i in issues if i['area'] == a) for a in ('Company', 'Customer', 'Supplier', 'Invoice')}})
