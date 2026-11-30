"""
Where a paid GSP / API provider plugs in.  Manual mode (the default) never calls anything: the ERP produces the exact JSON the
portal accepts (gst_tools.einvoice_payload / eway_payload) and you upload it.  When a provider is bought, add its small adapter
here (same two payloads, one request each) and switch the mode in GST -> API Settings. Nothing else in the ERP changes.
"""


class ProviderNotConnected(Exception):
    pass


class Provider:
    name = 'none'

    def generate_irn(self, payload):
        raise ProviderNotConnected('No API provider is connected. Download the e-invoice JSON and upload it on the e-invoice portal, then record the IRN.')

    def generate_eway(self, bill):
        raise ProviderNotConnected('No API provider is connected. Download the e-way bill JSON and upload it on the e-way bill portal, then record the number.')


PROVIDERS = {'none': Provider}     # 'gstinapi': GstinApiProvider, 'gstzen': GstZenProvider ... added when an account exists


def get_provider(setting):
    cls = PROVIDERS.get(setting.provider)
    if cls is None:
        raise ProviderNotConnected(f'The adapter for "{setting.provider}" is not installed yet. Share the provider API document / sandbox key and it is a small addition.')
    return cls()
