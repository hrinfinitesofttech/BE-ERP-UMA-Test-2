"""
When the shop-floor data was last cleared (reset_and_import_projects). Browsers clear their own saved copies of
that data when this changes, and the server does not take back records made before it.
"""
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

RESET_KIND = 'Shop-floor reset'


def last_reset():
    from apps.core.models import DataImportLog
    row = DataImportLog.objects.filter(entity_type=RESET_KIND).order_by('-created_at').first()
    return row.created_at if row else None


class DataResetView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        at = last_reset()
        return Response({'reset_at': at.isoformat() if at else ''})
