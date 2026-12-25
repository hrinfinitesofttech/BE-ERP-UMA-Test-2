"""
Where a GSP / API provider plugs in.  Manual mode (the default) never calls anything: the ERP produces the exact JSON the
portal accepts (gst_tools.einvoice_payload / eway_payload) and you upload it.  In API mode the chosen provider's adapter
sends the same payloads.  The keys live in IntegrationSetting and are never sent to the browser.

Installed adapters
  taxpro  TaxPro GSP (Chartered Information Systems Pvt Ltd) URL based e-invoice API:
          IRN generate / get / cancel and e-way bill by IRN.
"""
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

IST = ZoneInfo('Asia/Kolkata')


class ProviderNotConnected(Exception):
    pass


class ProviderError(Exception):
    """The provider or the government portal refused the request. `code` is the portal error code when there is one."""

    def __init__(self, message, code='', info=None, is_timeout=False):
        super().__init__(message)
        self.code = str(code or '')
        self.info = info or []
        self.is_timeout = bool(is_timeout)


class Provider:
    name = 'none'

    def __init__(self, setting=None):
        self.s = setting

    def generate_irn(self, payload):
        raise ProviderNotConnected('No API provider is connected. Download the e-invoice JSON and upload it on the e-invoice portal, then record the IRN.')

    def generate_eway(self, bill):
        raise ProviderNotConnected('No API provider is connected. Download the e-way bill JSON and upload it on the e-way bill portal, then record the number.')

    def cancel_irn(self, irn, reason, remark):
        raise ProviderNotConnected('No API provider is connected. Cancel the IRN on the e-invoice portal, then mark it cancelled here.')

    def generate_eway_by_irn(self, body):
        raise ProviderNotConnected('No API provider is connected. Download the e-way bill JSON and upload it on the e-way bill portal, then record the number.')

    def test(self):
        raise ProviderNotConnected('Choose a provider first.')


def _dt(v):
    """'2026-12-10 11:30:00' (IST, as the portal sends it) -> aware datetime."""
    if not v:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%d/%m/%Y %I:%M:%S %p', '%d/%m/%Y %H:%M:%S', '%Y-%m-%dT%H:%M:%S'):
        try:
            return datetime.strptime(str(v).strip()[:22], fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


class TaxProProvider(Provider):
    """TaxPro GSP, decrypted ("dec") URL based API. Credentials go in headers and in the query string, as their samples do."""
    name = 'taxpro'
    SANDBOX = ['https://gstsandbox.charteredinfo.com']
    LIVE = ['https://einvapi.charteredinfo.com', 'https://einvapimum1.charteredinfo.com', 'https://einvapidel2.charteredinfo.com']   # primary, backup 1, backup 2
    TIMEOUT = 45
    SANDBOX_GSTIN = '34AACCC1596Q002'      # TaxPro's public sandbox GSTIN
    SANDBOX_SELLER = {'Loc': 'Puducherry', 'Pin': 605001, 'Stcd': '34'}   # address that matches the sandbox GSTIN

    def sandbox_payload(self, payload):
        """The test account accepts only its own seller. Put that seller in, and because the sale then crosses a state border,
        show CGST + SGST as IGST. Used in sandbox mode only; a live invoice is sent exactly as the ERP made it."""
        p = json.loads(json.dumps(payload))
        seller = p['SellerDtls']
        seller['Gstin'] = self.gstin
        seller['Stcd'] = self.gstin[:2]
        if self.gstin == self.SANDBOX_GSTIN:
            seller.update(self.SANDBOX_SELLER)
        if p['BuyerDtls'].get('Stcd') != seller['Stcd']:
            for it in p['ItemList']:
                it['IgstAmt'] = round(it.get('IgstAmt', 0) + it.get('CgstAmt', 0) + it.get('SgstAmt', 0), 2)
                it['CgstAmt'] = it['SgstAmt'] = 0
            v = p['ValDtls']
            v['IgstVal'] = round(v.get('IgstVal', 0) + v.get('CgstVal', 0) + v.get('SgstVal', 0), 2)
            v['CgstVal'] = v['SgstVal'] = 0
        return p

    def __init__(self, setting):
        super().__init__(setting)
        missing = [label for value, label in ((setting.client_id, 'ASP ID'), (setting.client_secret, 'ASP password'), (setting.gst_username, 'API username'),
                                              (setting.gst_password, 'API password')) if not value]
        if missing:
            raise ProviderNotConnected('TaxPro is selected but these are not saved in GST → API Settings: ' + ', '.join(missing) + '.')

    # ------------------------------------------------------------------------------------------ plumbing
    @property
    def gstin(self):
        g = (self.s.api_gstin or '').strip().upper()
        if g:
            return g
        if self.s.sandbox:
            return self.SANDBOX_GSTIN
        from .gst_tools import company
        return company()['gstin']

    def servers(self):
        if (self.s.base_url or '').strip():
            return [self.s.base_url.strip().rstrip('/')]
        return self.SANDBOX if self.s.sandbox else self.LIVE

    def _creds(self, token=True):
        c = {'aspid': self.s.client_id, 'password': self.s.client_secret, 'Gstin': self.gstin, 'user_name': self.s.gst_username, 'eInvPwd': self.s.gst_password}
        if token:
            c['AuthToken'] = self.token()
        return c

    def _http(self, method, url, headers, body):
        """One request. Returns (status, text). Kept apart so tests can replace it."""
        data = json.dumps(body).encode('utf-8') if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={**headers, 'Content-Type': 'application/json', 'Accept': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=self.TIMEOUT) as r:
                return r.status, r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode('utf-8', 'replace')

    def _send(self, method, path, query=None, body=None, token=True):
        creds = self._creds(token)
        qs = urllib.parse.urlencode({**(query or {}), **creds})
        last = None
        for base in self.servers():                      # the backups are tried only when a server cannot be reached
            try:
                status, text = self._http(method, f'{base}{path}?{qs}', creds, body)
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
                last = e
                continue
            if status >= 500 and not text.strip().startswith('{'):
                last = ProviderError(f'TaxPro server {base} answered with error {status}.')
                continue
            return self._parse(text, status)
        if last is not None and 'Tunnel connection failed' in str(last):
            raise ProviderError('The server could not reach TaxPro: outbound HTTPS appears blocked by the server firewall or proxy. Allow outbound access to charteredinfo.com.')
        is_timeout = isinstance(last, (socket.timeout, TimeoutError)) or 'timed out' in str(last).lower()
        raise ProviderError(
            f'TaxPro could not be reached ({getattr(last, "reason", last)}). Check the internet connection and try again.',
            is_timeout=is_timeout,
        )

    @staticmethod
    def _parse(text, status=200):
        try:
            j = json.loads(text)
        except ValueError:
            raise ProviderError(f'TaxPro sent an answer that is not JSON (HTTP {status}): {text[:200]}')
        if not isinstance(j, dict):
            raise ProviderError(f'Unexpected answer from TaxPro: {str(j)[:200]}')
        ok = str(j.get('Status', j.get('status', j.get('status_cd', '')))).strip()
        if ok == '1':
            data = j.get('Data', j.get('data'))
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    pass
            return data if data is not None else {}
        errs = j.get('ErrorDetails') or j.get('errorDetails') or []
        if isinstance(errs, dict):
            errs = [errs]
        info = j.get('InfoDtls') or j.get('infoDtls') or []
        if errs:
            first = errs[0]
            code = first.get('ErrorCode') or first.get('errorCode') or ''
            msg = '; '.join(f"{e.get('ErrorCode') or e.get('errorCode') or ''} {e.get('ErrorMessage') or e.get('errorMessage') or ''}".strip() for e in errs)
            raise ProviderError(msg, code, info)
        err = j.get('error') or j.get('Error') or j.get('message') or j.get('Message')
        if isinstance(err, dict):
            raise ProviderError(err.get('message') or err.get('Message') or json.dumps(err)[:300], err.get('error_cd') or err.get('code') or '')
        raise ProviderError(str(err or f'TaxPro refused the request: {text[:300]}'))

    def _call(self, method, path, query=None, body=None):
        """Authenticated call; an expired / unknown token is renewed once."""
        try:
            return self._send(method, path, query, body)
        except ProviderError as e:
            if e.code in ('1005', '1004', '1006') or 'token' in str(e).lower():
                self.token(force=True)
                return self._send(method, path, query, body)
            raise

    # ------------------------------------------------------------------------------------------ session
    def token(self, force=False):
        s = self.s
        if not force and s.auth_token and s.token_expiry and s.token_expiry > timezone.now() + timedelta(minutes=5):
            return s.auth_token
        data = self._send('GET', '/eivital/dec/v1.04/auth', token=False) or {}
        tok = data.get('AuthToken') or data.get('authToken')
        if not tok:
            raise ProviderError('TaxPro did not return an auth token. Check the ASP ID / password and the API username / password.')
        s.auth_token = tok
        s.token_expiry = _dt(data.get('TokenExpiry')) or (timezone.now() + timedelta(hours=5))
        s.save(update_fields=['auth_token', 'token_expiry'])
        return tok

    def test(self):
        self.token(force=True)
        return {'ok': True, 'gstin': self.gstin, 'sandbox': self.s.sandbox, 'tokenExpiry': self.s.token_expiry.isoformat() if self.s.token_expiry else None}

    # ------------------------------------------------------------------------------------------ e-invoice
    @staticmethod
    def _irn_result(d):
        return {'irn': d.get('Irn', ''), 'ackNo': str(d.get('AckNo') or ''), 'ackDate': _dt(d.get('AckDt')), 'signedQrCode': d.get('SignedQRCode') or '',
                'qrCodeImage': d.get('QrCodeImage') or d.get('QRCodeImage') or '', 'ewbNo': str(d.get('EwbNo') or ''),
                'ewbDate': _dt(d.get('EwbDt')), 'ewbValidTill': _dt(d.get('EwbValidTill')), 'status': d.get('Status') or 'ACT'}

    def generate_irn(self, payload):
        try:
            d = self._call('POST', '/eicore/dec/v1.03/Invoice', {'QrCodeSize': 250}, payload) or {}
        except ProviderError as e:
            if e.is_timeout:
                # Timeout does NOT mean failure on IRP: return immediately so the worker doesn't hang behind Nginx,
                # and tell the operator to run Check / Reconcile IRN before retrying.
                raise ProviderError(
                    'Pending verification: TaxPro timed out while generating the IRN. Do NOT retry blindly — click "Check" (Reconcile IRN) first so no duplicate IRN is created.',
                    code='TIMEOUT',
                    is_timeout=True,
                )
            if e.code != '2150':
                raise
            # the invoice was registered before (e.g. the answer was lost): fetch its IRN instead of failing
            desc = next((i.get('Desc') for i in e.info if isinstance(i, dict) and i.get('Desc')), None)
            if isinstance(desc, str):
                try:
                    desc = json.loads(desc)
                except ValueError:
                    desc = None
            if isinstance(desc, dict) and desc.get('Irn'):
                full = self.get_irn(desc['Irn'])
                return {**full, 'duplicate': True}
            doc = payload['DocDtls']
            return {**self.irn_by_doc(doc['Typ'], doc['No'], doc['Dt']), 'duplicate': True}
        return {**self._irn_result(d), 'duplicate': False}

    def get_irn(self, irn):
        return self._irn_result(self._call('GET', f'/eicore/dec/v1.03/Invoice/irn/{irn}', {'QrCodeSize': 250}) or {})

    def irn_by_doc(self, doc_type, doc_no, doc_date):
        return self._irn_result(self._call('GET', '/eicore/dec/v1.03/Invoice/irnbydocdetails', {'doctype': doc_type, 'docnum': doc_no, 'docdate': doc_date}) or {})

    def cancel_irn(self, irn, reason, remark):
        d = self._call('POST', '/eicore/dec/v1.03/Invoice/Cancel', None, {'Irn': irn, 'CnlRsn': str(reason), 'CnlRem': remark[:100]}) or {}
        return {'irn': d.get('Irn', irn), 'cancelDate': _dt(d.get('CancelDate'))}

    # ------------------------------------------------------------------------------------------ e-way bill (part of the e-invoice API)
    def generate_eway_by_irn(self, body):
        d = self._call('POST', '/eiewb/dec/v1.03/ewaybill', None, body) or {}
        return {'ewbNo': str(d.get('EwbNo') or ''), 'ewbDate': _dt(d.get('EwbDt')), 'ewbValidTill': _dt(d.get('EwbValidTill'))}


PROVIDERS = {'none': Provider, 'taxpro': TaxProProvider}


def get_provider(setting):
    cls = PROVIDERS.get(setting.provider)
    if cls is None:
        raise ProviderNotConnected(f'The adapter for "{setting.provider}" is not installed yet. Share the provider API document / sandbox key and it is a small addition.')
    return cls(setting)
