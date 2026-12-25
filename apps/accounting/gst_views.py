"""/api/accounting/gst-tools/...  free GST helpers (see gst_tools.py)."""
import re
from datetime import date, datetime, timedelta

from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.utils import timezone
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.models import AuditLog
from . import gst_tools as T, posting
from .finance_models import IntegrationSetting
from .finance_views import FinanceReportView, month_end, parse_date, user_name
from .integration_providers import ProviderError, ProviderNotConnected, get_provider
from .models import EWayBill, SalesInvoice

SKIP = posting.SKIP_STATUSES
GOODS_WORDS = ('reactor', 'tank', 'vessel', 'chimney', 'machine', 'boiler', 'filter', 'hopper', 'conveyor', 'mixer', 'dryer', 'skid', 'duct', 'plate', 'pipe', 'structure', 'flange', 'equipment')


def _audit(request, action, page, record_id, notes='', old_value='', new_value=''):
    """Write a non-sensitive GST compliance audit log row (never pass secrets or tokens)."""
    try:
        u = getattr(request, 'user', None)
        AuditLog.objects.create(
            user_id=str(getattr(u, 'id', '') or ''),
            user_name=user_name(u) if u else '',
            role=str(getattr(u, 'role', '') or ('Super Admin' if getattr(u, 'is_superuser', False) else 'User')),
            department='Accounting & Finance',
            action=action,
            module='GST Compliance',
            page=page,
            record_id=str(record_id or ''),
            old_value=str(old_value or '')[:2000],
            new_value=str(new_value or '')[:2000],
            ip_address=str((request.META.get('HTTP_X_FORWARDED_FOR') or request.META.get('REMOTE_ADDR') or '').split(',')[0].strip())[:60],
            notes=str(notes or '')[:1000],
        )
    except Exception:
        pass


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
        _audit(request, 'UPDATE', 'API Settings', 'GST-CONFIG', f'provider={s.provider}, einvoice={s.einvoice_mode}, eway={s.eway_mode}, sandbox={s.sandbox}, api_gstin={s.api_gstin or "default"}')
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
            _audit(request, 'ERROR', 'E-Invoice', inv.invoice_number, f'IRN generate failed (timeout={getattr(e, "is_timeout", False)}, code={getattr(e, "code", "")}): {e}')
            if getattr(e, 'is_timeout', False):
                return Response({'error': str(e), 'code': 'TIMEOUT', 'pendingVerification': True}, status=504)
            return _fail(e)
        if not res.get('irn'):
            _audit(request, 'ERROR', 'E-Invoice', inv.invoice_number, 'Provider returned empty IRN')
            return Response({'error': 'The provider did not return an IRN.'}, status=502)
        with transaction.atomic():
            locked = SalesInvoice.objects.select_for_update().get(pk=inv.pk)
            if locked.irn:
                return Response({'irn': locked.irn, 'ackNo': locked.ack_no, 'ackDate': locked.ack_date.isoformat() if locked.ack_date else None,
                                 'ewayBillNo': locked.e_way_bill_number, 'duplicate': True, 'sandbox': s.sandbox})
            locked.irn, locked.ack_no, locked.ack_date, locked.einvoice_status = res['irn'], res['ackNo'], res['ackDate'], 'Generated'
            locked.signed_qr_code, locked.qr_code_image = res.get('signedQrCode', ''), res.get('qrCodeImage', '')
            if res.get('ewbNo'):
                _save_eway(locked, res['ewbNo'], res.get('ewbValidTill'), {}, res.get('ewbDate'))
            locked.save()
            inv = locked
        _audit(
            request,
            'APPROVE' if not res.get('duplicate') else 'UPDATE',
            'E-Invoice',
            inv.invoice_number,
            f'{"Sandbox" if s.sandbox else "Live"} IRN saved (duplicate={res.get("duplicate", False)}, reconciled={res.get("reconciled", False)})',
            new_value=f'irn={inv.irn[:16]}…, ack={inv.ack_no}, ewb={inv.e_way_bill_number}',
        )
        return Response({'irn': inv.irn, 'ackNo': inv.ack_no, 'ackDate': inv.ack_date.isoformat() if inv.ack_date else None, 'ewayBillNo': inv.e_way_bill_number,
                         'duplicate': res.get('duplicate', False), 'reconciled': res.get('reconciled', False), 'sandbox': s.sandbox})


class EInvoiceReconcileView(APIView):
    """Safe timeout recovery: query IRP by document number/date (or IRN) without sending another Generate request."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, invoice):
        s = IntegrationSetting.load()
        inv = SalesInvoice.objects.filter(invoice_number=invoice).first()
        if not inv:
            return Response({'error': 'Invoice not found.'}, status=404)
        if s.einvoice_mode != 'api':
            return Response({'error': 'Reconciliation with IRP requires API mode (TaxPro GSP connected).'}, status=400)
        try:
            provider = get_provider(s)
            res = provider.get_irn(inv.irn) if inv.irn else provider.irn_by_doc('INV', inv.invoice_number, inv.invoice_date.strftime('%d/%m/%Y'))
        except (ProviderNotConnected, ProviderError) as e:
            _audit(request, 'ERROR', 'E-Invoice', inv.invoice_number, f'Reconcile failed: {e}')
            return _fail(e)
        if not res.get('irn'):
            _audit(request, 'UPDATE', 'E-Invoice', inv.invoice_number, 'Reconcile checked IRP: no IRN found')
            return Response({'found': False, 'message': 'No IRN found on IRP for this invoice.'})
        if inv.irn and inv.irn != res['irn']:
            return Response({'error': 'IRP returned a different IRN than the saved one. Check manually before updating.'}, status=409)
        inv.irn = res['irn']
        inv.ack_no = res.get('ackNo') or inv.ack_no
        inv.ack_date = res.get('ackDate') or inv.ack_date
        inv.signed_qr_code = res.get('signedQrCode') or inv.signed_qr_code
        inv.qr_code_image = res.get('qrCodeImage') or inv.qr_code_image
        inv.einvoice_status = 'Cancelled' if str(res.get('status') or '').upper() in ('CNL', 'CANCELLED') else 'Generated'
        if res.get('ewbNo') and not inv.e_way_bill_number:
            _save_eway(inv, res['ewbNo'], res.get('ewbValidTill'), {}, res.get('ewbDate'))
        inv.save()
        _audit(request, 'UPDATE', 'E-Invoice', inv.invoice_number, f'Reconciled from IRP (status={inv.einvoice_status})', new_value=f'irn={inv.irn[:16]}…, ack={inv.ack_no}')
        return Response({'found': True, 'irn': inv.irn, 'ackNo': inv.ack_no, 'status': inv.einvoice_status, 'ewayBillNo': inv.e_way_bill_number})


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
        if inv.ack_date and timezone.now() - inv.ack_date > timedelta(hours=24) and s.einvoice_mode == 'api':
            return Response({'error': 'The 24-hour IRP cancellation window for this IRN has expired. Issue a GST Credit Note instead.'}, status=400)
        if s.einvoice_mode == 'api':
            try:
                get_provider(s).cancel_irn(inv.irn, reason, remark)
            except (ProviderNotConnected, ProviderError) as e:
                _audit(request, 'ERROR', 'E-Invoice', inv.invoice_number, f'IRN cancel failed: {e}')
                return _fail(e)
        inv.einvoice_status = 'Cancelled'
        inv.save()
        _audit(request, 'REJECT', 'E-Invoice', inv.invoice_number, f'IRN cancelled (reason={reason}): {remark}', old_value=f'irn={inv.irn[:16]}…')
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


class EInvoiceDocumentView(APIView):
    """Complete data payload to render the GST-compliant Tax Invoice / e-Invoice PDF from saved DB records."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, invoice):
        inv = SalesInvoice.objects.filter(invoice_number=invoice).first() or SalesInvoice.objects.filter(id=invoice).first()
        if not inv:
            return Response({'error': 'Invoice not found.'}, status=404)
        s = IntegrationSetting.load()
        c, b = T.company(), T.buyer_of(inv)
        intra = T.is_intra(inv, c['stateCode'], b['stateCode'])
        lines = T.invoice_lines(inv, intra)
        hsn_map = {}
        for l in lines:
            key = (l['hsn'] or '—', float(l['gstRate']))
            row = hsn_map.setdefault(key, {'hsn': key[0], 'gstRate': key[1], 'taxable': 0.0, 'cgst': 0.0, 'sgst': 0.0, 'igst': 0.0, 'totalTax': 0.0})
            row['taxable'] += float(l['taxable'])
            row['cgst'] += float(l['cgst'])
            row['sgst'] += float(l['sgst'])
            row['igst'] += float(l['igst'])
            row['totalTax'] += float(l['cgst'] + l['sgst'] + l['igst'])
        ewb = EWayBill.objects.filter(invoice_number=inv.invoice_number).order_by('-created_at').first()
        if not ewb and inv.e_way_bill_number:
            ewb = EWayBill.objects.filter(eway_bill_no=inv.e_way_bill_number).first()
        probs = T.readiness(inv) if b['gstin'] and not inv.irn else []
        if inv.einvoice_status == 'Cancelled':
            vstatus = 'Cancelled'
        elif inv.irn and (inv.signed_qr_code or inv.qr_code_image):
            vstatus = 'Sandbox Generated (Test)' if (s.einvoice_mode == 'api' and s.sandbox) else 'API Generated'
        elif inv.irn:
            vstatus = 'Manual Recorded (Verify on Portal)'
        elif probs:
            vstatus = 'Validation Error'
        elif (inv.status or '').lower() == 'draft':
            vstatus = 'Draft'
        elif not b['gstin']:
            vstatus = 'Not Required (B2C)'
        else:
            vstatus = 'Ready to Generate'
        hsn_warnings = [
            f'Line {l["n"]} ("{l["desc"][:40]}") uses SAC {l["hsn"]} (services) — verify whether a goods HSN is required.'
            for l in lines
            if l['hsn'].startswith('99') and any(w in l['desc'].lower() for w in GOODS_WORDS)
        ]
        return Response({
            'company': c,
            'buyer': {
                **b,
                'state': b['state'] or T.STATES.get(b['stateCode'], ''),
                'placeOfSupply': inv.place_of_supply or (f"{T.STATES.get(b['stateCode'], '')} ({b['stateCode']})" if b['stateCode'] else ''),
            },
            'invoice': {
                'invoiceNo': inv.invoice_number,
                'invoiceDate': inv.invoice_date.isoformat() if inv.invoice_date else '',
                'dueDate': inv.due_date.isoformat() if inv.due_date else '',
                'salesOrderNumber': inv.sales_order_number,
                'customerPoNumber': inv.customer_po_number,
                'projectId': inv.project_id,
                'jobNumber': inv.job_number,
                'deliveryChallanNumber': inv.delivery_challan_number,
                'paymentTerms': inv.payment_terms or '30 Days Net from Delivery',
                'termsAndConditions': inv.terms_and_conditions,
                'status': inv.status,
                'reverseCharge': 'N',
                'intraState': intra,
                'taxableAmount': float(inv.taxable_amount or inv.subtotal or 0),
                'discountTotal': float(inv.discount_total or 0),
                'cgstAmount': float(inv.cgst_amount or inv.cgst_total or 0),
                'sgstAmount': float(inv.sgst_amount or inv.sgst_total or 0),
                'igstAmount': float(inv.igst_amount or inv.igst_total or 0),
                'taxTotal': float(inv.tax_total or (inv.cgst_amount + inv.sgst_amount + inv.igst_amount)),
                'roundOff': float(inv.round_off or 0),
                'grandTotal': float(inv.grand_total or 0),
                'irn': inv.irn,
                'ackNo': inv.ack_no,
                'ackDate': inv.ack_date.isoformat() if inv.ack_date else '',
                'einvoiceStatus': inv.einvoice_status,
                'signedQrCode': inv.signed_qr_code,
                'qrCodeImage': inv.qr_code_image,
                'eWayBillNumber': inv.e_way_bill_number,
            },
            'lines': [
                {
                    'sl': l['n'], 'description': l['desc'], 'hsn': l['hsn'], 'isService': l['isService'],
                    'qty': float(l['qty']), 'unit': l['unit'], 'rate': float(l['rate']),
                    'gross': float(l['gross']), 'discount': float(l['discount']), 'taxable': float(l['taxable']),
                    'gstRate': float(l['gstRate']), 'cgst': float(l['cgst']), 'sgst': float(l['sgst']),
                    'igst': float(l['igst']), 'total': float(l['total']),
                }
                for l in lines
            ],
            'hsnSummary': list(hsn_map.values()),
            'ewayBill': {
                'ewayBillNo': ewb.eway_bill_no, 'status': ewb.status, 'vehicleNumber': ewb.vehicle_number,
                'transporterName': ewb.transporter_name, 'transporterId': ewb.transporter_id,
                'distanceKm': ewb.distance_km, 'validFrom': ewb.valid_from.isoformat() if ewb.valid_from else '',
                'validUpto': ewb.valid_upto.isoformat() if ewb.valid_upto else '',
                'consignmentValue': float(ewb.consignment_value or 0),
            } if ewb else None,
            'sandbox': s.sandbox,
            'mode': s.einvoice_mode,
            'verificationStatus': vstatus,
            'problems': probs,
            'hsnWarnings': hsn_warnings,
        })


class ConnectionTestView(APIView):
    """Log in to the provider with the saved keys. Nothing is generated and nothing is charged."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        if not _manager(request):
            return Response({'error': 'Only a manager or admin can test the connection.'}, status=403)
        try:
            res = get_provider(IntegrationSetting.load()).test()
            _audit(request, 'UPDATE', 'API Settings', 'GST-TEST', f'Connection OK ({("sandbox" if res.get("sandbox") else "live")}, gstin={res.get("gstin")})')
            return Response(res)
        except (ProviderNotConnected, ProviderError) as e:
            _audit(request, 'ERROR', 'API Settings', 'GST-TEST', f'Connection failed: {e}')
            return _fail(e)


# ----------------------------------------------------------------------------------------------- e-way bill
class EwayListView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        period = _period(request)
        s = IntegrationSetting.load()
        have = {}
        for ewb in EWayBill.objects.exclude(invoice_number='').order_by('-created_at'):
            prev = have.get(ewb.invoice_number)
            if prev is None or (prev.status != 'Active' and ewb.status == 'Active'):
                have[ewb.invoice_number] = ewb
        rows = []
        for i in invoices_of(period):
            value = float(i.grand_total)
            required = value > float(s.eway_threshold)
            e = have.get(i.invoice_number)
            ewb_no = e.eway_bill_no if e else (i.e_way_bill_number or '')
            mismatch = ''
            if e and e.status != 'Cancelled':
                if abs(float(e.consignment_value or 0) - value) > 1:
                    mismatch = f'EWB value ₹{float(e.consignment_value or 0):,.2f} != Invoice ₹{value:,.2f}'
                elif (e.customer_name or '').strip().lower() != (i.customer_name or '').strip().lower():
                    mismatch = f'EWB customer "{e.customer_name}" != Invoice "{i.customer_name}"'
            rows.append({'invoiceNo': i.invoice_number, 'date': i.invoice_date.isoformat(), 'customer': i.customer_name, 'value': value, 'required': required,
                         'irn': i.irn if i.einvoice_status != 'Cancelled' else '', 'einvoiceStatus': i.einvoice_status or '',
                         'ewayBillNo': ewb_no, 'ewbStatus': e.status if e else ('Generated' if i.e_way_bill_number else ''),
                         'validFrom': e.valid_from.isoformat() if e and e.valid_from else None,
                         'validUpto': e.valid_upto.isoformat() if e and e.valid_upto else None,
                         'vehicleNumber': e.vehicle_number if e else '', 'transporterName': e.transporter_name if e else '', 'distanceKm': e.distance_km if e else 0,
                         'mismatch': mismatch,
                         'status': (e.status if e else 'Generated') if ewb_no else ('Pending' if required else 'Not required (value below limit)')})
        return Response({'period': period, 'threshold': float(s.eway_threshold), 'rows': rows,
                         'pending': sum(1 for r in rows if r['required'] and (not r['ewayBillNo'] or r['ewbStatus'] == 'Cancelled')),
                         'mode': s.eway_mode, 'sandbox': s.sandbox, 'provider': s.provider,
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
        if inv.e_way_bill_number and EWayBill.objects.filter(eway_bill_no=inv.e_way_bill_number, status='Active').exists():
            return Response({'error': f'E-way bill {inv.e_way_bill_number} is already active on this invoice.'}, status=400)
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
            _audit(request, 'ERROR', 'E-Way Bill', inv.invoice_number, f'EWB generate failed: {e}')
            return _fail(e)
        if not res.get('ewbNo'):
            _audit(request, 'ERROR', 'E-Way Bill', inv.invoice_number, 'Provider returned empty EWB number')
            return Response({'error': 'The provider did not return an e-way bill number.'}, status=502)
        _save_eway(inv, res['ewbNo'], res.get('ewbValidTill'), {**t, 'distanceKm': distance}, res.get('ewbDate'))
        inv.save()
        _audit(request, 'APPROVE', 'E-Way Bill', res['ewbNo'], f'{"Sandbox" if s.sandbox else "Live"} EWB generated from IRN for {inv.invoice_number}', new_value=f'vehicle={t["vehicleNo"]}, dist={distance}km')
        return Response({'ewayBillNo': res['ewbNo'], 'validUpto': res['ewbValidTill'].isoformat() if res.get('ewbValidTill') else None, 'invoice': inv.invoice_number, 'sandbox': s.sandbox}, status=201)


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
        _audit(request, 'CREATE', 'E-Way Bill', no, f'Manual EWB recorded for {inv.invoice_number}', new_value=f'vehicle={(d.get("vehicle_no") or d.get("vehicleNo") or "").upper()}, dist={d.get("distance_km") or d.get("distanceKm") or 0}km')
        return Response({'ewayBillNo': no, 'invoice': inv.invoice_number}, status=201)


class EwayDetailView(APIView):
    """Full E-Way Bill print summary from saved DB records + linked Sales Invoice (no hardcoded supplier GSTIN)."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, ewb_no):
        ewb = EWayBill.objects.filter(eway_bill_no=ewb_no).first() or EWayBill.objects.filter(id=ewb_no).first()
        if not ewb:
            return Response({'error': 'E-Way Bill not found.'}, status=404)
        s = IntegrationSetting.load()
        c = T.company()
        inv = SalesInvoice.objects.filter(invoice_number=ewb.invoice_number).first() if ewb.invoice_number else None
        b = T.buyer_of(inv) if inv else {'name': ewb.customer_name, 'gstin': ewb.customer_gstin, 'address': ewb.delivery_address, 'shipping': ewb.delivery_address,
                                         'city': '', 'state': T.STATES.get((ewb.customer_gstin or '')[:2], ''), 'pincode': ewb.delivery_pincode,
                                         'stateCode': (ewb.customer_gstin or '')[:2]}
        intra = T.is_intra(inv, c['stateCode'], b['stateCode']) if inv else (b['stateCode'] == c['stateCode'] if b['stateCode'] else True)
        lines = T.invoice_lines(inv, intra) if inv else []
        mismatches = []
        if inv:
            if abs(float(ewb.consignment_value or 0) - float(inv.grand_total or 0)) > 1:
                mismatches.append(f'Consignment value (₹{float(ewb.consignment_value or 0):,.2f}) does not match invoice {inv.invoice_number} grand total (₹{float(inv.grand_total or 0):,.2f}).')
            if (ewb.customer_name or '').strip().lower() != (inv.customer_name or '').strip().lower():
                mismatches.append(f'Customer on E-Way Bill ("{ewb.customer_name}") does not match invoice ("{inv.customer_name}").')
            if ewb.invoice_date and inv.invoice_date and ewb.invoice_date != inv.invoice_date:
                mismatches.append(f'Document date on E-Way Bill ({ewb.invoice_date}) does not match invoice ({inv.invoice_date}).')
        return Response({
            'ewayBill': {
                'ewayBillNo': ewb.eway_bill_no, 'invoiceNumber': ewb.invoice_number, 'invoiceDate': ewb.invoice_date.isoformat() if ewb.invoice_date else '',
                'deliveryChallanNumber': ewb.delivery_challan_number, 'status': ewb.status, 'transporterName': ewb.transporter_name,
                'transporterId': ewb.transporter_id, 'vehicleNumber': ewb.vehicle_number, 'distanceKm': ewb.distance_km,
                'consignmentValue': float(ewb.consignment_value or 0), 'validFrom': ewb.valid_from.isoformat() if ewb.valid_from else '',
                'validUpto': ewb.valid_upto.isoformat() if ewb.valid_upto else '', 'remarks': ewb.remarks,
                'deliveryAddress': ewb.delivery_address or b.get('shipping') or b.get('address') or '',
                'deliveryPincode': ewb.delivery_pincode or b.get('pincode') or '',
            },
            'company': c,
            'recipient': {**b, 'state': b.get('state') or T.STATES.get(b.get('stateCode', ''), '')},
            'invoice': {
                'invoiceNo': inv.invoice_number, 'irn': inv.irn, 'einvoiceStatus': inv.einvoice_status,
                'taxableAmount': float(inv.taxable_amount or inv.subtotal or 0),
                'cgstAmount': float(inv.cgst_amount or inv.cgst_total or 0),
                'sgstAmount': float(inv.sgst_amount or inv.sgst_total or 0),
                'igstAmount': float(inv.igst_amount or inv.igst_total or 0),
                'grandTotal': float(inv.grand_total or 0),
                'intraState': intra,
            } if inv else None,
            'items': [
                {'hsn': l['hsn'], 'description': l['desc'], 'qty': float(l['qty']), 'unit': l['unit'], 'taxable': float(l['taxable']),
                 'gstRate': float(l['gstRate']), 'cgstRate': float(l['gstRate'] / 2) if intra else 0, 'sgstRate': float(l['gstRate'] / 2) if intra else 0,
                 'igstRate': 0 if intra else float(l['gstRate'])}
                for l in lines
            ],
            'sandbox': s.sandbox,
            'mode': s.eway_mode,
            'mismatches': mismatches,
        })


class EwayUpdateVehicleView(APIView):
    """Record updated Part-B vehicle/transporter details. (Standalone EWB API update needs TaxPro EWB API docs.)"""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, ewb_no):
        ewb = EWayBill.objects.filter(eway_bill_no=ewb_no).first()
        if not ewb:
            return Response({'error': 'E-Way Bill not found.'}, status=404)
        if ewb.status == 'Cancelled':
            return Response({'error': 'Cannot update vehicle on a cancelled E-Way Bill.'}, status=400)
        t = _transport(request.data)
        probs = []
        if not (t['vehicleNo'] or t['transporterId']):
            probs.append('Vehicle number or Transporter ID is needed.')
        if t['vehicleNo'] and not re.fullmatch(r'[A-Z]{2}[0-9A-Z]{2,4}[A-Z]{0,3}[0-9]{1,4}', t['vehicleNo']) and not t['vehicleNo'].startswith('TMP'):
            probs.append(f'Vehicle number {t["vehicleNo"]} does not look right (e.g. GJ06AX4471).')
        if t['transporterId'] and not T.validate_gstin(t['transporterId'])['valid'] and not re.fullmatch(r'\d{2}[A-Z0-9]{13}', t['transporterId']):
            probs.append('Transporter ID must be a 15-character GSTIN / TRANSIN.')
        if probs:
            return Response({'error': 'Vehicle / transporter details are invalid.', 'problems': probs}, status=400)
        old = f'vehicle={ewb.vehicle_number}, transporter={ewb.transporter_name}, id={ewb.transporter_id}'
        if t['vehicleNo']:
            ewb.vehicle_number = t['vehicleNo']
        if t['transporterName']:
            ewb.transporter_name = t['transporterName']
        if t['transporterId']:
            ewb.transporter_id = t['transporterId']
        if t['distanceKm']:
            try:
                ewb.distance_km = int(float(t['distanceKm']))
            except ValueError:
                pass
        reason = str(request.data.get('reason') or '').strip()
        if reason:
            ewb.remarks = f'{ewb.remarks}\n[{timezone.localdate()}] Vehicle updated: {reason}'.strip()[:1000]
        ewb.save()
        _audit(request, 'UPDATE', 'E-Way Bill', ewb.eway_bill_no, f'Part-B recorded update ({reason or "no reason"})', old_value=old,
               new_value=f'vehicle={ewb.vehicle_number}, transporter={ewb.transporter_name}, id={ewb.transporter_id}')
        return Response({
            'ewayBillNo': ewb.eway_bill_no,
            'vehicleNumber': ewb.vehicle_number,
            'transporterName': ewb.transporter_name,
            'note': 'Recorded in ERP only. Update Part-B on ewaybillgst.gov.in as well until TaxPro standalone E-Way Bill API documentation is integrated.',
        })


class EwayCancelView(APIView):
    """Mark an E-Way Bill cancelled (manager/admin only, checks 24-hour window)."""
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, ewb_no):
        if not _manager(request):
            return Response({'error': 'Only a manager or admin can cancel an E-Way Bill.'}, status=403)
        ewb = EWayBill.objects.filter(eway_bill_no=ewb_no).first()
        if not ewb:
            return Response({'error': 'E-Way Bill not found.'}, status=404)
        if ewb.status == 'Cancelled':
            return Response({'error': 'E-Way Bill is already cancelled.'}, status=400)
        remark = str(request.data.get('remark') or '').strip() or 'Cancelled'
        if ewb.valid_from and timezone.now() - ewb.valid_from > timedelta(hours=24) and not request.data.get('confirm_portal_cancelled'):
            return Response({'error': 'The 24-hour government E-Way Bill cancellation window has expired. Cancel/reject it on ewaybillgst.gov.in (if eligible) first, or confirm portal cancellation.'}, status=400)
        ewb.status = 'Cancelled'
        ewb.remarks = f'{ewb.remarks}\n[{timezone.localdate()}] Cancelled: {remark}'.strip()[:1000]
        ewb.save()
        _audit(request, 'REJECT', 'E-Way Bill', ewb.eway_bill_no, f'Marked cancelled: {remark}', old_value='Active', new_value='Cancelled')
        return Response({
            'ewayBillNo': ewb.eway_bill_no,
            'status': 'Cancelled',
            'note': 'Marked cancelled in ERP. Ensure the E-Way Bill is also cancelled on ewaybillgst.gov.in (standalone EWB cancel API requires TaxPro EWB API docs).',
        })


class LogsView(APIView):
    """GST Compliance API & user audit trail (never contains passwords or auth tokens)."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        rows = AuditLog.objects.filter(module='GST Compliance').order_by('-timestamp')[:200]
        return Response({'logs': [
            {
                'id': r.id, 'timestamp': r.timestamp.isoformat(), 'userName': r.user_name, 'role': r.role,
                'action': r.action, 'page': r.page, 'recordId': r.record_id, 'notes': r.notes,
                'oldValue': r.old_value, 'newValue': r.new_value,
            } for r in rows
        ]})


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
            for l in T.invoice_lines(inv, T.is_intra(inv, c['stateCode'], T.buyer_of(inv)['stateCode'])):
                if l['hsn'].startswith('99') and any(w in l['desc'].lower() for w in GOODS_WORDS):
                    add('Invoice', inv.invoice_number, f'Line {l["n"]} ("{l["desc"][:35]}") uses SAC {l["hsn"]} (services) — verify HSN classification with CA.', '/accounting/sales-invoices', 'Open sales invoices')

        for ewb in EWayBill.objects.exclude(invoice_number='').exclude(status='Cancelled')[:200]:
            inv = SalesInvoice.objects.filter(invoice_number=ewb.invoice_number).first()
            if inv and abs(float(ewb.consignment_value or 0) - float(inv.grand_total or 0)) > 1:
                add('Invoice', ewb.eway_bill_no, f'E-Way Bill value (₹{float(ewb.consignment_value or 0):,.2f}) mismatches invoice {inv.invoice_number} (₹{float(inv.grand_total or 0):,.2f}).', '/accounting/e-waybill', 'Open E-Way Bills')
        return Response({'issues': issues, 'count': len(issues), 'ok': not issues,
                         'summary': {a: sum(1 for i in issues if i['area'] == a) for a in ('Company', 'Customer', 'Supplier', 'Invoice')}})
