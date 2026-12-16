from apps.core.softdelete import SoftDeleteViewSetMixin
import logging
from datetime import datetime
from django.db import transaction
from django.db.models import Q
from rest_framework import viewsets, permissions, status
from rest_framework.response import Response
from rest_framework.decorators import action

from . import stock as STK

from .models import (
    ItemCategory,
    UOMMaster,
    ItemMaster,
    Warehouse,
    WarehouseLocation,
    GoodsReceiptNote,
    QCInspection,
    StockBalance,
    StockReservation,
    MaterialIssue,
    MaterialReturn,
    StockLedgerEntry,
    ScrapEntry,
    StockTransfer,
    StockAdjustment,
)
from .serializers import (
    ItemCategorySerializer,
    UOMMasterSerializer,
    ItemMasterSerializer,
    WarehouseSerializer,
    WarehouseLocationSerializer,
    GoodsReceiptNoteSerializer,
    QCInspectionSerializer,
    StockBalanceSerializer,
    StockReservationSerializer,
    MaterialIssueSerializer,
    MaterialReturnSerializer,
    StockLedgerEntrySerializer,
    ScrapEntrySerializer,
    StockTransferSerializer,
    StockAdjustmentSerializer,
)



def _both_cases(d):
    """Item lines arrive with their keys turned into snake_case by the camelCase parser (accepted_quantity), but the
    code below reads camelCase (acceptedQuantity). Give every line both spellings, so quantities are never read as 0
    (a GRN used to add NO stock because of this)."""
    if not isinstance(d, dict):
        return d
    out = dict(d)
    for k, v in d.items():
        if isinstance(k, str) and '_' in k:
            parts = k.split('_')
            out.setdefault(parts[0] + ''.join(x[:1].upper() + x[1:] for x in parts[1:]), v)
    return out

def _drop_taken_number(data, model, field, camel):
    """A number counted in the browser may already exist on the server: then forget it, and the server numbers the
    document itself (it used to be refused, and the stock movement silently never happened)."""
    wanted = data.get('id') or data.get(field) or data.get(camel)
    if wanted and model.all_objects.filter(Q(id=wanted) | Q(**{field: wanted})).exists():
        for k in ('id', field, camel):
            data.pop(k, None)
    return data


class StockDocumentMixin(SoftDeleteViewSetMixin):
    """Deleting a stock document (GRN, issue, return, transfer, adjustment) takes back what it did to stock;
    restoring it does it again. Refused with a clear message when the stock is no longer there."""
    stock_ref = ''
    stock_types = ()

    def perform_destroy(self, instance):
        from rest_framework.exceptions import ValidationError
        ref = getattr(instance, self.stock_ref)
        try:
            with transaction.atomic():
                STK.undo(ref, f'Cancelled {ref}', getattr(self.request.user, 'username', ''))
                instance.delete(user=self.request.user)
        except STK.StockError as ex:
            raise ValidationError({'error': f'{ref} cannot be deleted: its stock is already used. {ex}'})

    @action(detail=True, methods=['post'], url_path='restore')
    def restore(self, request, pk=None):
        obj = self._find_any(pk)
        resp = SoftDeleteViewSetMixin.restore(self, request, pk)
        if resp.status_code == 200 and obj is not None:
            ref = getattr(obj, self.stock_ref)
            try:
                STK.undo(ref, f'Restored {ref}', getattr(request.user, 'username', ''), types=list(self.stock_types), sign=1)
            except STK.StockError as ex:
                obj.delete(user=request.user)
                return Response({'error': f'{ref} cannot be restored: {ex}'}, status=status.HTTP_400_BAD_REQUEST)
        return resp


class ItemCategoryViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ItemCategory.objects.all().order_by('-id')
    serializer_class = ItemCategorySerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        """The code is always made here (RMS, MS-PLT...), unique among every category ever made; a name already
        used in the same place (main, or sub of the same main) is refused."""
        from .catalog import main_id, same_category, unique_category_code
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        name = str(data.get('name') or data.get('categoryName') or '').strip()
        if not name:
            return Response({'error': 'Write the category name.'}, status=status.HTTP_400_BAD_REQUEST)
        parent_id = str(data.get('parent_id') or data.get('parentId') or '').strip()
        parent = None
        if parent_id:
            parent = ItemCategory.objects.filter(pk=parent_id).first()
            if not parent:
                return Response({'error': 'The main category of this sub category is not found.'},
                                status=status.HTTP_400_BAD_REQUEST)
        dup = same_category(name, parent_id)
        if dup:
            where = f' in {parent.name}' if parent else ''
            return Response({'error': f'"{dup.name}"{where} already exists (code {dup.code}).'},
                            status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            code = unique_category_code(name, parent.code if parent else '')
            for k in ('categoryCode', 'categoryName', 'parentId'):
                data.pop(k, None)
            data.update({'name': name, 'code': code, 'id': main_id(code), 'parent_id': parent_id})
            if 'description' not in data:
                data['description'] = data.get('desc') or ''
            serializer = self.get_serializer(data=data)
            serializer.is_valid(raise_exception=True)
            self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        """The code and the place stay as made; a new name may not be one already used in the same place."""
        from .catalog import same_category
        inst = self.get_object()
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        for k in ('code', 'categoryCode', 'id', 'parent_id', 'parentId'):
            data.pop(k, None)
        name = str(data.get('name') or '').strip()
        if 'name' in data:
            if not name:
                return Response({'error': 'Write the category name.'}, status=status.HTTP_400_BAD_REQUEST)
            dup = same_category(name, inst.parent_id, exclude_id=inst.pk)
            if dup:
                return Response({'error': f'"{dup.name}" already exists (code {dup.code}).'},
                                status=status.HTTP_400_BAD_REQUEST)
            data['name'] = name
        serializer = self.get_serializer(inst, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)

    def perform_update(self, serializer):
        """A renamed category is renamed on its items too (items keep the category by name)."""
        old = ItemCategory.objects.get(pk=serializer.instance.pk)
        cat = serializer.save()
        if old.name != cat.name:
            field = 'sub_category' if cat.parent_id else 'category'
            q = ItemMaster.all_objects.filter(**{field: old.name})
            if cat.parent_id:
                parent = ItemCategory.all_objects.filter(id=cat.parent_id).first()
                if parent:
                    q = q.filter(category=parent.name)
            q.update(**{field: cat.name})

    def perform_destroy(self, instance):
        from rest_framework.exceptions import ValidationError
        if ItemCategory.objects.filter(parent_id=instance.id).exists():
            raise ValidationError({'error': f'"{instance.name}" still has sub categories. Remove them first.'})
        if instance.parent_id:
            parent = ItemCategory.all_objects.filter(id=instance.parent_id).first()
            used = ItemMaster.objects.filter(sub_category=instance.name, category=parent.name if parent else '')
        else:
            used = ItemMaster.objects.filter(category=instance.name)
        n = used.exclude(status='Inactive').count()
        if n:
            raise ValidationError({'error': f'{n} item(s) are in "{instance.name}". Move them to another category first.'})
        instance.delete(user=self.request.user)


class UOMMasterViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = UOMMaster.objects.all().order_by('-id')
    serializer_class = UOMMasterSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        if not data.get('id'):
            data['id'] = data.get('code') or data.get('uomCode') or f"UOM-{UOMMaster.all_objects.count() + 1:03d}"
        if 'code' not in data:
            data['code'] = data.get('uomCode') or data.get('id')
        if 'name' not in data:
            data['name'] = data.get('uomName') or data.get('name') or data.get('code') or 'Unit'
        if 'description' not in data:
            data['description'] = data.get('desc') or ''
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ItemMasterViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ItemMaster.objects.all().order_by('-created_at', '-id')
    serializer_class = ItemMasterSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        from .catalog import item_code_for, same_item
        main = str(data.get('category') or data.get('categoryName') or '').strip()
        sub = str(data.get('sub_category') or data.get('subCategory') or '').strip()
        name = str(data.get('item_name') or data.get('itemName') or '').strip()
        if name:
            dup = same_item(name, main, sub)
            if dup:
                return Response({'error': f'"{dup.item_name}" already exists as {dup.item_code}. '
                                          f'Use that item, or add Stock In to it.', 'itemCode': dup.item_code},
                                status=status.HTTP_400_BAD_REQUEST)
        typed = str(data.get('item_code') or data.get('itemCode') or '').strip()
        if not typed or ItemMaster.all_objects.filter(item_code__iexact=typed).exists() \
                or ItemMaster.all_objects.filter(pk=typed).exists():
            # the code is made here: the next free one of its sub-category (MS-PLT-001), else of its main category;
            # a code already used (even by a removed item) is never given again
            data['item_code'] = item_code_for(main, sub)
            data.pop('itemCode', None)
            data['id'] = data['item_code']                # a number the browser made up is not kept
        if not data.get('id'):
            data['id'] = data.get('item_code') or data.get('itemCode') or f"ITM-{ItemMaster.all_objects.count() + 1:04d}"
        if 'item_code' not in data:
            data['item_code'] = data.get('itemCode') or data.get('id')
        if 'item_name' not in data:
            data['item_name'] = data.get('itemName') or 'Item'
        if 'item_type' not in data:
            data['item_type'] = data.get('itemType') or 'Raw Material'
        if 'category' not in data:
            data['category'] = data.get('categoryName') or 'General'
        if 'sub_category' not in data:
            data['sub_category'] = data.get('subCategory') or ''
        if 'specification' not in data:
            data['specification'] = data.get('spec') or ''
        if 'brand_make' not in data:
            data['brand_make'] = data.get('brandMake') or ''
        if 'hsn_sac' not in data:
            data['hsn_sac'] = data.get('hsnSac') or '72193200'
        if 'gst_rate' not in data:
            data['gst_rate'] = data.get('gstRate') or 18.0
        if 'uom' not in data:
            data['uom'] = data.get('uomCode') or 'Kg'
        if 'minimum_stock' not in data:
            data['minimum_stock'] = data.get('minimumStock') or 0
        if 'maximum_stock' not in data:
            data['maximum_stock'] = data.get('maximumStock') or 0
        if 'reorder_level' not in data:
            data['reorder_level'] = data.get('reorderLevel') or 0
        if 'unit_cost' not in data:
            data['unit_cost'] = data.get('standardCost') or data.get('unitCost') or 0

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            self.perform_create(serializer)
            item = serializer.instance
            # "Stock Quantity" typed on the new item is its opening stock: it used to be dropped, so the item
            # started at 0 on the server and later issues had nothing to take from
            opening = STK._f(STK.line_value(data, 'currentStock', 'openingStock', 'stockQuantity'))
            if opening > 0 and not STK.rows_for(item.item_code).exists():
                STK.move(item.item_code, opening, 'Opening Stock', item.item_code,
                         warehouse_id=STK.line_value(data, 'defaultWarehouseId', 'warehouseId') or 'WH-001',
                         name=item.item_name, rate=item.unit_cost, by=getattr(request.user, 'username', ''), item=item)
            if item.storage_location:
                StockBalance.objects.filter(item_code=item.item_code).update(location=item.storage_location[:100])
        return Response(self.get_serializer(item).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        """The item code stays as made; the changed item may not become one that already exists."""
        from .catalog import same_item
        inst = self.get_object()
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        for k in ('item_code', 'itemCode', 'id'):
            data.pop(k, None)
        name = str(data.get('item_name') or data.get('itemName') or inst.item_name).strip()
        main = str(data.get('category') or data.get('categoryName') or inst.category).strip()
        sub = data.get('sub_category', data.get('subCategory', inst.sub_category))
        dup = same_item(name, main, str(sub or '').strip(), exclude_pk=inst.pk)
        if dup:
            return Response({'error': f'"{dup.item_name}" already exists as {dup.item_code}.', 'itemCode': dup.item_code},
                            status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(inst, data=data, partial=True)  # the code is never sent back
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='stock-in')
    def stock_in(self, request, pk=None):
        """Stock put in by hand (old stock found in the store, stock count, material without a GRN).
        qty in the item's unit, or in its second unit (inAltUnit) which is turned into the main unit by altFactor."""
        item = self.get_object()
        d = request.data
        qty = STK._f(STK.line_value(d, 'quantity', 'qty'))
        alt = str(STK.line_value(d, 'inAltUnit', 'in_alt_unit') or '').lower() in ('1', 'true', 'yes')
        if alt:
            if not item.alt_unit or not item.alt_factor:
                return Response({'error': f'{item.item_name} has no second unit set.'}, status=status.HTTP_400_BAD_REQUEST)
            qty = qty * item.alt_factor
        if qty <= 0:
            return Response({'error': 'Give a quantity more than 0.'}, status=status.HTTP_400_BAD_REQUEST)
        rate = STK._f(STK.line_value(d, 'rate', 'unitRate'))
        location = str(STK.line_value(d, 'location', 'storageLocation') or item.storage_location or '').strip()[:100]
        ref = str(STK.line_value(d, 'reference', 'projectNumber', 'jobNumber', 'remarks') or '').strip()[:64] or \
            f"MANUAL-{datetime.now().strftime('%Y%m%d')}"
        warehouse = str(STK.line_value(d, 'warehouseId', 'warehouse_id') or 'WH-001')
        try:
            with transaction.atomic():
                closing = STK.move(item.item_code, qty, 'Manual Stock In', ref, warehouse_id=warehouse,
                                   name=item.item_name, rate=rate or item.unit_cost,
                                   by=getattr(request.user, 'username', ''), item=item)
                if location:
                    StockBalance.objects.filter(item_code=item.item_code, warehouse_id__iexact=warehouse).update(location=location)
                if location and location != item.storage_location:
                    item.storage_location = location
                    item.save(update_fields=['storage_location', 'updated_at'])
                if rate and not item.unit_cost:
                    item.unit_cost = rate
                    item.save(update_fields=['unit_cost', 'updated_at'])
        except STK.StockError as ex:
            return Response({'error': str(ex)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'itemCode': item.item_code, 'added': qty, 'uom': item.uom, 'stock': closing,
                         'reference': ref, 'location': location})

    @action(detail=False, methods=['post'], url_path='import-excel')
    def import_excel(self, request):
        """
        Batch imports items, categories, UOMs, and opening stock balances from an uploaded Excel (.xlsx/.xls) or CSV file,
        or from a JSON array of items.
        """
        import re
        import openpyxl

        uploaded_file = request.FILES.get('file')
        raw_items_json = request.data.get('items')

        rows_to_process = []

        if uploaded_file:
            fname = uploaded_file.name.lower()
            if fname.endswith(('.xlsx', '.xlsm', '.xltx')):
                wb = openpyxl.load_workbook(uploaded_file, data_only=True)
                ws = wb.active
                for r in ws.iter_rows(values_only=True):
                    if r and any(r):
                        rows_to_process.append([str(c if c is not None else '').strip() for c in r])
            elif fname.endswith('.csv'):
                import csv
                decoded_file = uploaded_file.read().decode('utf-8', errors='ignore').splitlines()
                reader = csv.reader(decoded_file)
                for r in reader:
                    if r and any(r):
                        rows_to_process.append([str(c if c is not None else '').strip() for c in r])
            else:
                return Response({'error': 'Unsupported file format. Please upload .xlsx or .csv'}, status=status.HTTP_400_BAD_REQUEST)

        # Header detection and row parsing
        items_to_save = []
        if rows_to_process:
            first_row = [c.lower() for c in rows_to_process[0]]
            has_header = any('code' in c or 'name' in c or 'item' in c or 'particular' in c for c in first_row)
            start_idx = 1 if has_header else 0

            code_col = 0
            name_col = 1
            cat_col = 2
            uom_col = 3
            qty_col = 4
            cost_col = 5

            if has_header:
                for idx, col_name in enumerate(first_row):
                    if 'code' in col_name: code_col = idx
                    elif 'name' in col_name or 'particular' in col_name or 'material' in col_name: name_col = idx
                    elif 'cat' in col_name: cat_col = idx
                    elif 'uom' in col_name or 'unit' in col_name: uom_col = idx
                    elif 'qty' in col_name or 'stock' in col_name or 'quantity' in col_name: qty_col = idx
                    elif 'cost' in col_name or 'rate' in col_name or 'price' in col_name: cost_col = idx

            for r in rows_to_process[start_idx:]:
                if not any(r): continue
                c_name = r[name_col] if name_col < len(r) else ''
                if not c_name or c_name.lower() in ['particulars', 'quantity', 'total', 'nan']:
                    continue

                c_code = r[code_col] if code_col < len(r) else ''
                c_cat = r[cat_col] if cat_col < len(r) else ''
                c_uom = r[uom_col] if uom_col < len(r) else ''
                c_qty = r[qty_col] if qty_col < len(r) else '0'
                c_cost = r[cost_col] if cost_col < len(r) else '0'

                items_to_save.append({
                    'item_code': c_code,
                    'item_name': c_name,
                    'category': c_cat or 'General',
                    'uom': c_uom or 'NOS',
                    'quantity': c_qty,
                    'unit_cost': c_cost
                })
        elif isinstance(raw_items_json, list):
            items_to_save = raw_items_json

        if not items_to_save:
            return Response({'error': 'No valid item rows found in the uploaded file.'}, status=status.HTTP_400_BAD_REQUEST)

        imported_count = 0
        updated_count = 0

        for idx, it in enumerate(items_to_save):
            raw_name = str(it.get('item_name') or it.get('itemName') or it.get('name') or '').strip()
            raw_name = re.sub(r'_x000D_', '', raw_name)
            raw_name = re.sub(r'[\r\n\t]+', ' ', raw_name).strip()
            if not raw_name: continue

            raw_cat = str(it.get('category') or it.get('categoryName') or 'General Materials').strip()
            raw_cat = re.sub(r'[\r\n\t]+', ' ', raw_cat).strip()

            raw_uom = str(it.get('uom') or it.get('uomCode') or it.get('unit') or 'NOS').strip().upper()
            if not raw_uom or raw_uom == 'NAN': raw_uom = 'NOS'

            raw_code = str(it.get('item_code') or it.get('itemCode') or it.get('code') or '').strip()
            if not raw_code or raw_code == 'NAN':
                slug = re.sub(r'[^A-Z0-9]', '', raw_name.upper())[:12]
                raw_code = f"ITM-{slug}-{idx+1:04d}"

            # Ensure UOM exists
            if not UOMMaster.objects.filter(code=raw_uom).exists():
                UOMMaster.objects.create(
                    id=f"UOM-{raw_uom}",
                    code=raw_uom,
                    name=raw_uom,
                    description=f"Unit of measurement: {raw_uom}"
                )

            # Ensure Category exists
            cat_code = re.sub(r'[^A-Z0-9]', '', raw_cat.upper())[:16] or 'GEN'
            if not ItemCategory.objects.filter(name=raw_cat).exists() and not ItemCategory.objects.filter(code=cat_code).exists():
                ItemCategory.objects.create(
                    id=f"CAT-{cat_code}",
                    code=cat_code,
                    name=raw_cat,
                    description=f"Category for {raw_cat}"
                )

            qty = 0.0
            try:
                qty = float(str(it.get('quantity') or it.get('stock') or 0).replace(',', '').strip())
            except Exception:
                qty = 0.0

            cost = 0.0
            try:
                cost = float(str(it.get('unit_cost') or it.get('rate') or it.get('cost') or 0).replace(',', '').strip())
            except Exception:
                cost = 0.0

            item, created = ItemMaster.objects.update_or_create(
                item_code=raw_code,
                defaults={
                    'id': f"ITM-{raw_code}",
                    'item_name': raw_name,
                    'category': raw_cat,
                    'uom': raw_uom,
                    'unit_cost': cost,
                    'status': 'Active'
                }
            )

            StockBalance.objects.update_or_create(
                id=f"STK-{raw_code}",
                defaults={
                    'item_id': item.id,
                    'item_code': raw_code,
                    'item_name': raw_name,
                    'category': raw_cat,
                    'uom': raw_uom,
                    'warehouse_id': 'wh-main',
                    'warehouse_name': 'Main Raw Material Warehouse',
                    'quantity': qty,
                    'available_quantity': qty,
                    'unit_rate': cost,
                    'total_value': round(qty * cost, 2)
                }
            )

            if created:
                imported_count += 1
            else:
                updated_count += 1

        return Response({
            'success': True,
            'imported_count': imported_count,
            'updated_count': updated_count,
            'total_processed': imported_count + updated_count,
            'message': f"Successfully processed {imported_count + updated_count} items ({imported_count} new imported, {updated_count} updated)!"
        })

    @action(detail=False, methods=['get'], url_path='download-template')
    def download_template(self, request):
        import csv
        from django.http import HttpResponse
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="store_items_template.csv"'
        writer = csv.writer(response)
        writer.writerow(['Item Code', 'Item Name', 'Category', 'UOM', 'Opening Stock', 'Unit Cost', 'Minimum Stock'])
        writer.writerow(['ALN-M10-20', 'ALN 02- M10 x 20 Allencap Screw', 'Allen Cap Screws', 'NOS', '128', '15.0', '20'])
        writer.writerow(['BRG-6205', 'BRG - 6205 Skf Bearing', 'Bearings & Housings', 'NOS', '5', '350.0', '2'])
        writer.writerow(['PLT-SS304-10', '10MM SS 304 Plate', 'SS 304 Plates', 'KG', '27.72', '240.0', '50'])
        return response


class WarehouseViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = Warehouse.objects.all().order_by('-id')
    serializer_class = WarehouseSerializer
    permission_classes = [permissions.IsAuthenticated]


class WarehouseLocationViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = WarehouseLocation.objects.all().order_by('-id')
    serializer_class = WarehouseLocationSerializer
    permission_classes = [permissions.IsAuthenticated]


logger = logging.getLogger(__name__)


class GoodsReceiptNoteViewSet(StockDocumentMixin, viewsets.ModelViewSet):
    stock_ref = 'grn_number'
    stock_types = ('GRN', 'QC Accepted')
    queryset = GoodsReceiptNote.objects.all().order_by('-created_at', '-id')
    serializer_class = GoodsReceiptNoteSerializer
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        import threading
        if not hasattr(self.__class__, '_create_lock'):
            self.__class__._create_lock = threading.Lock()

        with self.__class__._create_lock:
            data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
            _drop_taken_number(data, GoodsReceiptNote, 'grn_number', 'grnNumber')
            if not data.get('id') and not data.get('grn_number') and not data.get('grnNumber'):
                count = GoodsReceiptNote.all_objects.count() + 1
                code = f"GRN-2026-{count:04d}"
                while GoodsReceiptNote.objects.filter(Q(id=code) | Q(grn_number=code)).exists():
                    count += 1
                    code = f"GRN-2026-{count:04d}"
                data['id'] = code
                data['grn_number'] = code
            elif not data.get('id'):
                data['id'] = data.get('grn_number') or data.get('grnNumber')

            if 'grn_number' not in data:
                data['grn_number'] = data.get('grnNumber') or data.get('id')
            if 'date' not in data:
                data['date'] = data.get('grnDate') or data.get('receiptDate') or datetime.now().strftime('%Y-%m-%d')
            if 'po_id' not in data:
                data['po_id'] = data.get('poId') or ''
            if 'po_number' not in data:
                data['po_number'] = data.get('poNumber') or ''
            if 'supplier_id' not in data:
                data['supplier_id'] = data.get('supplierId') or 'SUP-001'
            if 'supplier_name' not in data:
                data['supplier_name'] = data.get('supplierName') or 'Supplier'
            if 'challan_number' not in data:
                data['challan_number'] = data.get('deliveryChallanNumber') or data.get('challanNumber') or ''
            if 'invoice_number' not in data:
                data['invoice_number'] = data.get('invoiceNumber') or ''
            if 'vehicle_number' not in data:
                data['vehicle_number'] = data.get('vehicleNumber') or ''
            if 'received_by' not in data:
                data['received_by'] = data.get('receivedBy') or 'Store Officer'
            if 'warehouse_id' not in data:
                data['warehouse_id'] = data.get('warehouseId') or 'WH-001'
            if 'notes' not in data:
                data['notes'] = data.get('remarks') or data.get('notes') or ''
            if 'items' not in data or not data['items']:
                data['items'] = []

            # "Inspection required = Yes": the material waits for QC, whatever status the screen sent
            if _needs_qc(data.get('inspection_required', data.get('inspectionRequired'))):
                data['inspection_required'] = 'Yes'
                data['status'] = 'Inspection Pending'
                data['qc_status'] = 'Pending'
            else:
                data['inspection_required'] = 'No'

            serializer = self.get_serializer(data=data)
            serializer.is_valid(raise_exception=True)
            grn = serializer.save()

            # Stock comes in now only when no inspection is pending; otherwise on QC acceptance / "Inward to stock"
            if str(grn.status or '').strip().lower() not in STK.PENDING_GRN:
                _grn_inward(grn, getattr(request.user, 'username', ''))

            _update_po_receipt_status(grn)
            return Response(GoodsReceiptNoteSerializer(grn).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='inward')
    def inward(self, request, pk=None):
        """'Inward to stock' for a GRN that was waiting for inspection."""
        grn = self.get_object()
        if _needs_qc(grn.inspection_required) and str(grn.status or '').strip().lower() in STK.PENDING_GRN:
            return Response({'error': 'This GRN needs QC inspection. Stock is added when QC accepts the material.'},
                            status=status.HTTP_400_BAD_REQUEST)
        if str(grn.status or '').strip().lower() == 'rejected':
            return Response({'error': 'This GRN was rejected by QC.'}, status=status.HTTP_400_BAD_REQUEST)
        n = _grn_inward(grn, getattr(request.user, 'username', ''))
        if str(grn.status or '').strip().lower() in STK.PENDING_GRN:
            grn.status = 'Accepted'
            grn.save(update_fields=['status'])
        return Response({'grnNumber': grn.grn_number, 'linesAdded': n, 'status': grn.status})


def _needs_qc(value):
    return str(value or '').strip().lower() in ('yes', 'true', '1')


def _grn_lines(grn):
    for itm in (grn.items or []):
        if isinstance(itm, dict):
            yield _both_cases(itm)


def _grn_inward(grn, by='', accepted=None):
    """Put a GRN's accepted quantities into stock, once per item (a second call adds nothing).
    accepted: {item code (lower): qty} from a QC inspection, else the quantities on the GRN lines."""
    added = 0
    lines = {}   # one posting per item: lines of the same item are added up
    for itm in _grn_lines(grn):
        code, name, item = STK.resolve_code(itm)
        if not code:
            continue
        if accepted is not None:
            qty = accepted.get(code.lower(), accepted.get(str(STK.line_value(itm, 'itemCode') or '').lower(), 0))
        else:
            qty = STK._f(STK.line_value(itm, 'acceptedQuantity', 'acceptedQty', 'receivedQuantity', 'receivedQty', 'quantity'))
        key = code.lower()
        if key not in lines:
            lines[key] = [itm, code, name, item, qty]
        elif accepted is None:
            lines[key][4] += qty
    for itm, code, name, item, qty in lines.values():
        if qty <= 0 or STK.already_posted(grn.grn_number, code, ['GRN', 'QC Accepted']):
            continue
        rate = STK._f(STK.line_value(itm, 'unitPrice', 'unitRate', 'rate'))
        if not item:
            # a GRN line for an item that is not in the item master yet: create it, so its stock is visible
            item = ItemMaster.objects.create(id=code[:64], item_code=code, item_name=name or code,
                                             category=itm.get('category') or 'Raw Material', uom=itm.get('uom') or 'Nos',
                                             unit_cost=rate, status='Active')
        STK.move(code, qty, 'GRN' if accepted is None else 'QC Accepted', grn.grn_number, warehouse_id=grn.warehouse_id,
                 name=name, rate=rate, date=grn.date, by=by or grn.received_by, item=item)
        added += 1
    return added


def _update_po_receipt_status(grn):
    """After a GRN the purchase order shows how much has arrived: 'Partially Received' or 'Received'."""
    try:
        from apps.purchase.models import PurchaseOrder
        po = None
        if grn.po_id:
            po = PurchaseOrder.objects.filter(Q(id=grn.po_id) | Q(po_number=grn.po_id)).first()
        if not po and grn.po_number:
            po = PurchaseOrder.objects.filter(Q(po_number=grn.po_number) | Q(id=grn.po_number)).first()
        if not po:
            return
        def code(x):
            x = _both_cases(x)
            return str(x.get('itemCode') or x.get('partNumber') or x.get('itemName') or '').strip().lower()
        ordered = {}
        for it in (po.items or []):
            it = _both_cases(it)
            ordered[code(it)] = ordered.get(code(it), 0) + float(it.get('orderedQuantity') or it.get('quantity') or 0)
        received = {}
        for g in GoodsReceiptNote.objects.filter(Q(po_number=po.po_number) | Q(po_id=po.id)):
            for it in (g.items or []):
                it = _both_cases(it)
                received[code(it)] = received.get(code(it), 0) + float(it.get('acceptedQuantity') or it.get('receivedQuantity') or it.get('quantity') or 0)
        if not ordered:
            return
        full = all(received.get(k, 0) >= q for k, q in ordered.items() if q > 0)
        po.status = 'Received' if full else 'Partially Received'
        po.save(update_fields=['status'])
    except Exception:
        pass  # never block the GRN itself


def _qc_to_stock(qc, by=''):
    """A passed / partly passed inspection puts the accepted quantity of its GRN into stock (once)."""
    result = str(qc.overall_result or '').strip().lower()
    if qc.grn_number and result in ('fail', 'failed', 'rejected', 'reject'):
        grn = GoodsReceiptNote.objects.filter(Q(grn_number=qc.grn_number) | Q(id=qc.grn_id or qc.grn_number)).first()
        if grn and str(grn.status or '').strip().lower() in STK.PENDING_GRN:
            grn.status, grn.qc_status = 'Rejected', 'Fail'
            grn.save(update_fields=['status', 'qc_status'])
        return
    if not qc.grn_number or result not in ('pass', 'passed', 'accepted', 'partial', 'partially accepted', 'conditional'):
        return
    grn = GoodsReceiptNote.objects.filter(Q(grn_number=qc.grn_number) | Q(id=qc.grn_id or qc.grn_number)).first()
    if not grn or str(grn.status or '').strip().lower() == 'rejected':
        return
    accepted = {}
    for itm in (qc.items or []):
        if isinstance(itm, dict):
            itm = _both_cases(itm)
            code, _, _ = STK.resolve_code(itm)
            q = STK._f(STK.line_value(itm, 'acceptedQuantity', 'acceptedQty'))
            if code and q > 0:
                accepted[code.lower()] = accepted.get(code.lower(), 0) + q
    if accepted:
        _grn_inward(grn, by, accepted)
        if str(grn.status or '').strip().lower() in STK.PENDING_GRN:
            grn.status = 'Accepted' if result.startswith('pass') or result == 'accepted' else 'Partially Accepted'
            grn.qc_status = 'Pass'
            grn.save(update_fields=['status', 'qc_status'])


class QCInspectionViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = QCInspection.objects.all().order_by('-created_at', '-id')
    serializer_class = QCInspectionSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        if not data.get('id') and not data.get('inspection_number') and not data.get('inspectionNumber'):
            code = f"QC-2026-{QCInspection.all_objects.count() + 1:04d}"
            data['id'] = code
            data['inspection_number'] = code
        elif not data.get('id'):
            data['id'] = data.get('inspection_number') or data.get('inspectionNumber')

        if 'grn_id' not in data:
            data['grn_id'] = data.get('grnId') or ''
        if 'grn_number' not in data:
            data['grn_number'] = data.get('grnNumber') or ''
        if 'inspection_date' not in data:
            data['inspection_date'] = data.get('inspectionDate') or datetime.now().strftime('%Y-%m-%d')
        if 'inspector' not in data:
            data['inspector'] = data.get('inspectorName') or data.get('inspector') or 'Suresh Patel (Sr. QC Lead)'
        if 'overall_result' not in data:
            data['overall_result'] = data.get('qcResult') or data.get('result') or 'Pass'
        if 'remarks' not in data:
            data['remarks'] = data.get('remarks') or ''

        if 'items' not in data or not data['items']:
            item_code = data.get('itemCode') or data.get('item_code') or 'RAW-MAT'
            item_name = data.get('itemName') or data.get('item_name') or 'Material'
            acc_qty = data.get('acceptedQuantity') or data.get('acceptedQty') or data.get('sampleQuantity', 1)
            rej_qty = data.get('rejectedQuantity') or data.get('rejectedQty') or 0
            supp = data.get('supplierName') or data.get('supplier_name') or 'Supplier'
            data['items'] = [{
                'itemCode': item_code,
                'itemName': item_name,
                'acceptedQuantity': acc_qty,
                'rejectedQuantity': rej_qty,
                'supplierName': supp,
            }]

        target_id = data.get('id')
        existing = QCInspection.objects.filter(id=target_id).first() if target_id else None
        if not existing and data.get('grn_number'):
            existing = QCInspection.objects.filter(grn_number=data.get('grn_number')).first()

        with transaction.atomic():
            if existing:
                serializer = self.get_serializer(existing, data=data, partial=True)
                serializer.is_valid(raise_exception=True)
                qc = serializer.save()
                code = status.HTTP_200_OK
            else:
                serializer = self.get_serializer(data=data)
                serializer.is_valid(raise_exception=True)
                qc = serializer.save()
                code = status.HTTP_201_CREATED
            _qc_to_stock(qc, getattr(request.user, 'username', ''))
        return Response(QCInspectionSerializer(qc).data, status=code)


class StockBalanceViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = StockBalance.objects.all().order_by('item_code')
    serializer_class = StockBalanceSerializer
    permission_classes = [permissions.IsAuthenticated]


class StockReservationViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = StockReservation.objects.all().order_by('-reserved_date')
    serializer_class = StockReservationSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        if not data.get('id') and not data.get('reservation_number') and not data.get('reservationNumber'):
            code = f"RES-2026-{StockReservation.all_objects.count() + 1:04d}"
            data['id'] = code
            data['reservation_number'] = code
        elif not data.get('id'):
            data['id'] = data.get('reservation_number') or data.get('reservationNumber')

        target_id = data.get('id')
        existing = StockReservation.objects.filter(id=target_id).first() if target_id else None
        if existing:
            serializer = self.get_serializer(existing, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            res = serializer.save()
            return Response(StockReservationSerializer(res).data, status=status.HTTP_200_OK)

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        res = serializer.save()
        return Response(StockReservationSerializer(res).data, status=status.HTTP_201_CREATED)


class MaterialIssueViewSet(StockDocumentMixin, viewsets.ModelViewSet):
    stock_ref = 'issue_number'
    stock_types = ('Material Issue',)
    queryset = MaterialIssue.objects.all().order_by('-created_at', '-id')
    serializer_class = MaterialIssueSerializer
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        _drop_taken_number(data, MaterialIssue, 'issue_number', 'issueNumber')
        if not data.get('id') and not data.get('issue_number') and not data.get('issueNumber'):
            n = MaterialIssue.all_objects.count() + 1
            code = f"ISSUE-2026-{n:04d}"
            while MaterialIssue.objects.filter(Q(id=code) | Q(issue_number=code)).exists():
                n += 1
                code = f"ISSUE-2026-{n:04d}"
            data['id'] = code
            data['issue_number'] = code
        elif not data.get('id'):
            data['id'] = data.get('issue_number') or data.get('issueNumber')

        if 'issue_number' not in data:
            data['issue_number'] = data.get('issueNumber') or data.get('id')
        if 'project_id' not in data:
            data['project_id'] = data.get('projectId') or ''
        if 'job_number' not in data:
            data['job_number'] = data.get('jobId') or data.get('jobNumber') or data.get('job_number') or ''
        if 'work_order_id' not in data:
            data['work_order_id'] = data.get('workOrderNumber') or data.get('work_order_id') or data.get('workOrderId') or ''
        if 'bom_number' not in data:
            data['bom_number'] = data.get('bomNumber') or ''
        if 'bom_revision' not in data:
            data['bom_revision'] = data.get('bomRevision') or 'Rev-01'
        if 'production_stage' not in data:
            data['production_stage'] = data.get('productionStage') or data.get('stage') or ''
        if 'issued_to' not in data:
            data['issued_to'] = data.get('requestedBy') or data.get('issuedTo') or data.get('issued_to') or 'Production Head'
        if 'issued_by' not in data:
            data['issued_by'] = data.get('issuedBy') or data.get('issued_by') or (getattr(request.user, 'name', '') or getattr(request.user, 'username', ''))
        if 'issue_date' not in data:
            data['issue_date'] = data.get('issueDate') or data.get('issue_date') or datetime.now().strftime('%Y-%m-%d')
        if 'warehouse_id' not in data:
            data['warehouse_id'] = data.get('warehouseId') or data.get('warehouse_id') or 'wh-main'
        if 'warehouse_name' not in data:
            data['warehouse_name'] = data.get('warehouseName') or data.get('warehouse_name') or 'Main Raw Material Warehouse'
        if 'total_issue_value' not in data:
            data['total_issue_value'] = data.get('totalIssueValue') or data.get('total_issue_value') or 0
        if 'notes' not in data:
            data['notes'] = data.get('remarks') or data.get('notes') or ''
        if 'status' not in data:
            data['status'] = data.get('status') or 'Fully Issued'

        # Guard: never issue more than is in stock (all warehouses of the item together)
        _pre_items = data.get('items') or []
        if isinstance(_pre_items, str):
            try:
                import json as _json
                _pre_items = _json.loads(_pre_items)
            except Exception:
                _pre_items = []
        _pre_items = [_both_cases(x) for x in (_pre_items if isinstance(_pre_items, list) else []) if isinstance(x, dict)]
        qty_keys = ('issuedQuantity', 'issuedQty', 'quantity')
        shortages = STK.check_outward(_pre_items, qty_keys)
        if shortages:
            return Response({'error': 'Not enough stock for this issue: ' + '; '.join(shortages), 'shortages': shortages},
                            status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        issue = serializer.save()

        # Take the issued quantities out of stock (exact item, never below zero) and log them in the stock ledger
        try:
            for itm in _pre_items:
                qty = STK._f(STK.line_value(itm, *qty_keys))
                code, name, item = STK.resolve_code(itm)
                if qty > 0 and code:
                    STK.move(code, -qty, 'Material Issue', issue.issue_number, warehouse_id=issue.warehouse_id, name=name,
                             rate=STK.line_value(itm, 'unitPrice', 'unitRate'), date=issue.issue_date, by=issue.issued_to, item=item)
        except STK.StockError as ex:
            transaction.set_rollback(True)
            return Response({'error': str(ex)}, status=status.HTTP_400_BAD_REQUEST)

        if issue.job_number:
            try:
                from apps.projects.models import ProjectJobMaster, ProjectPlanningStage
                pjm = ProjectJobMaster.objects.filter(job_number=issue.job_number).first() or \
                      ProjectJobMaster.objects.filter(id=issue.job_number).first()
                if pjm:
                    pjm.current_status = 'in_progress'
                    pjm.stage = 'Shop Assembly & Fabrication'
                    if (pjm.progress_percent or 0) < 50:
                        pjm.progress_percent = 50
                    pjm.save()

                stages = ProjectPlanningStage.objects.filter(project_id=issue.project_id)
                for st in stages:
                    if any(w in st.name.lower() for w in ['material', 'procurement', 'store', 'inward']):
                        st.status = 'completed'
                        st.progress = 100
                        st.save()
            except Exception:
                logger.exception('Project sync after material issue %s failed', issue.issue_number)

        return Response(MaterialIssueSerializer(issue).data, status=status.HTTP_201_CREATED)


def _damaged_qty(line):
    return max(0.0, STK._f(STK.line_value(line, 'damagedQuantity')))


def _returned_qty(line):
    """Everything that came back on this line: usable plus damaged."""
    good = STK._f(STK.line_value(line, 'returnQuantity', 'returnQty'))
    if STK.line_value(line, 'returnQuantity', 'returnQty') is None and not _damaged_qty(line):
        good = STK._f(STK.line_value(line, 'quantity'))
    return max(0.0, good) + _damaged_qty(line)


class MaterialReturnViewSet(StockDocumentMixin, viewsets.ModelViewSet):
    stock_ref = 'return_number'
    stock_types = ('Material Return',)
    queryset = MaterialReturn.objects.all().order_by('-created_at', '-id')
    serializer_class = MaterialReturnSerializer
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        _drop_taken_number(data, MaterialReturn, 'return_number', 'returnNumber')
        if not data.get('id') and not data.get('return_number') and not data.get('returnNumber'):
            n = MaterialReturn.all_objects.count() + 1
            code = f"RET-2026-{n:04d}"
            while MaterialReturn.all_objects.filter(Q(id=code) | Q(return_number=code)).exists():
                n += 1
                code = f"RET-2026-{n:04d}"
            data['id'] = code
            data['return_number'] = code
        elif not data.get('id'):
            data['id'] = data.get('return_number') or data.get('returnNumber')

        if 'return_number' not in data:
            data['return_number'] = data.get('returnNumber') or data.get('id')
        if 'project_id' not in data:
            data['project_id'] = data.get('projectId') or 'PRJ-2026-0001'
        if 'job_number' not in data:
            data['job_number'] = data.get('jobId') or data.get('jobNumber') or data.get('job_number') or ''
        if 'work_order_number' not in data:
            data['work_order_number'] = data.get('workOrderNumber') or data.get('work_order_number') or ''
        if 'material_issue_number' not in data:
            data['material_issue_number'] = data.get('materialIssueNumber') or data.get('issueNo') or data.get('material_issue_number') or ''
        if 'returned_by' not in data:
            data['returned_by'] = data.get('returnedBy') or data.get('returned_by') or (request.user.get_full_name() or request.user.username)
        if 'received_by' not in data:
            data['received_by'] = data.get('receivedBy') or data.get('received_by') or (getattr(request.user, 'name', '') or getattr(request.user, 'username', ''))
        if 'department' not in data:
            data['department'] = data.get('department') or 'Production'
        if 'return_date' not in data:
            data['return_date'] = data.get('returnDate') or data.get('return_date') or datetime.now().strftime('%Y-%m-%d')
        if 'warehouse_id' not in data:
            data['warehouse_id'] = data.get('warehouseId') or data.get('warehouse_id') or 'wh-main'
        if 'warehouse_name' not in data:
            data['warehouse_name'] = data.get('warehouseName') or data.get('warehouse_name') or 'Main Raw Material Warehouse'
        if 'total_return_value' not in data:
            data['total_return_value'] = data.get('totalReturnValue') or data.get('total_return_value') or 0
        if 'notes' not in data:
            data['notes'] = data.get('remarks') or data.get('notes') or ''
        if 'status' not in data:
            data['status'] = data.get('status') or 'Completed'

        # Material can only come back from an issue slip, and never more than that slip issued minus what already came back
        issue_no = str(data.get('material_issue_number') or '').strip()
        issue = MaterialIssue.objects.filter(Q(issue_number=issue_no) | Q(id=issue_no)).first() if issue_no else None
        if not issue:
            return Response({'error': 'Select the material issue slip this material was issued on (no such issue slip found).'},
                            status=status.HTTP_400_BAD_REQUEST)
        issued_by_code = {}
        for ln in (issue.items or []):
            if isinstance(ln, dict):
                c, _, _ = STK.resolve_code(ln)
                q = STK._f(STK.line_value(ln, 'issuedQuantity', 'issuedQty', 'quantity'))
                if c:
                    issued_by_code[c.lower()] = issued_by_code.get(c.lower(), 0) + q
        returned_by_code = {}
        for old_ret in MaterialReturn.objects.filter(material_issue_number__in=[issue.issue_number, issue.id]):
            for ln in (old_ret.items or []):
                if isinstance(ln, dict):
                    c, _, _ = STK.resolve_code(ln)
                    if c:
                        returned_by_code[c.lower()] = returned_by_code.get(c.lower(), 0) + _returned_qty(ln)
        asked = {}
        for itm in (data.get('items') or []):
            if not isinstance(itm, dict):
                continue
            c, name, _ = STK.resolve_code(itm)
            q = _returned_qty(_both_cases(itm))
            if q <= 0:
                continue
            if not c or c.lower() not in issued_by_code:
                return Response({'error': f"{name or c or 'This item'} was not issued on {issue.issue_number}."}, status=status.HTTP_400_BAD_REQUEST)
            asked[c.lower()] = asked.get(c.lower(), 0) + q
            left = issued_by_code[c.lower()] - returned_by_code.get(c.lower(), 0)
            if asked[c.lower()] > left + 1e-9:
                return Response({'error': f"{name or c}: issued {issued_by_code[c.lower()]:g} on {issue.issue_number}, already returned "
                                          f"{returned_by_code.get(c.lower(), 0):g}, so at most {max(left, 0):g} can come back."},
                                status=status.HTTP_400_BAD_REQUEST)
        if not asked:
            return Response({'error': 'Enter a return quantity.'}, status=status.HTTP_400_BAD_REQUEST)
        data['material_issue_number'] = issue.issue_number

        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        ret = serializer.save()

        # Returned material goes back into stock
        for itm in (ret.items or []):
            if not isinstance(itm, dict):
                continue
            itm = _both_cases(itm)
            qty = _returned_qty(itm) - _damaged_qty(itm)
            code, name, item = STK.resolve_code(itm)
            damaged = _damaged_qty(itm)
            if damaged > 0 and code:
                number = f'SCR-{ret.return_number}-{code}'[:64]
                if not ScrapEntry.all_objects.filter(Q(id=number) | Q(scrap_number=number)).exists():
                    ScrapEntry.objects.create(
                        id=number, scrap_number=number, date=ret.return_date, source='Material Return',
                        source_reference=ret.return_number, item_code=code, item_name=name or '', quantity=damaged,
                        uom=getattr(item, 'uom', '') or 'Kg', job_id=ret.job_number,
                        estimated_value=damaged * (getattr(item, 'unit_cost', 0) or 0),
                        reason='Returned damaged / not usable', created_by=ret.received_by)
            sealed = str(STK.line_value(itm, 'packingStatus') or '').lower() == 'sealed'
            if qty > 0 and code:
                STK.move(code, qty, 'Material Return', ret.return_number, warehouse_id=ret.warehouse_id, name=name,
                         rate=STK.line_value(itm, 'unitPrice', 'unitRate', 'standardCost'), date=ret.return_date,
                         by=ret.returned_by, item=item, sealed=sealed)

        return Response(MaterialReturnSerializer(ret).data, status=status.HTTP_201_CREATED)


class StockLedgerEntryViewSet(viewsets.ModelViewSet):
    queryset = StockLedgerEntry.objects.all().order_by('-created_at')
    serializer_class = StockLedgerEntrySerializer
    permission_classes = [permissions.IsAuthenticated]


class ScrapEntryViewSet(SoftDeleteViewSetMixin, viewsets.ModelViewSet):
    queryset = ScrapEntry.objects.all().order_by('-date', '-id')
    serializer_class = ScrapEntrySerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        _drop_taken_number(data, ScrapEntry, 'scrap_number', 'scrapNumber')
        no = data.get('scrap_number') or data.get('scrapNumber')
        if not no:
            seq = ScrapEntry.all_objects.count() + 1
            no = f"SCR-{datetime.now().year}-{seq:04d}"
            while ScrapEntry.all_objects.filter(Q(scrap_number=no) | Q(id=no)).exists():
                seq += 1
                no = f"SCR-{datetime.now().year}-{seq:04d}"
        data['scrap_number'] = no
        if not data.get('id') or ScrapEntry.all_objects.filter(id=data.get('id')).exists():
            data['id'] = no
        data['date'] = data.get('date') or data.get('entry_date') or data.get('entryDate') or datetime.now().strftime('%Y-%m-%d')
        data['created_by'] = data.get('created_by') or data.get('createdBy') or (request.user.get_full_name() or request.user.username)
        if float(data.get('quantity') or 0) <= 0:
            return Response({'error': 'Scrap quantity must be more than 0.'}, status=status.HTTP_400_BAD_REQUEST)
        s = self.get_serializer(data=data)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=status.HTTP_201_CREATED)


class StockTransferViewSet(StockDocumentMixin, viewsets.ModelViewSet):
    stock_ref = 'transfer_number'
    stock_types = ('Stock Transfer Out', 'Stock Transfer In')
    queryset = StockTransfer.objects.all().order_by('-created_at')
    serializer_class = StockTransferSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        _drop_taken_number(data, StockTransfer, 'transfer_number', 'transferNumber')
        if not data.get('id') and not data.get('transfer_number') and not data.get('transferNumber'):
            n = StockTransfer.all_objects.count() + 1
            code = f"TRN-2026-{n:04d}"
            while StockTransfer.all_objects.filter(Q(id=code) | Q(transfer_number=code)).exists():
                n += 1
                code = f"TRN-2026-{n:04d}"
            data['id'] = code
            data['transfer_number'] = code
        elif not data.get('id'):
            data['id'] = data.get('transfer_number') or data.get('transferNumber')

        if 'transfer_number' not in data:
            data['transfer_number'] = data.get('transferNumber') or data.get('id')
        if 'transfer_date' not in data:
            data['transfer_date'] = data.get('transferDate') or datetime.now().strftime('%Y-%m-%d')
        if 'from_warehouse_id' not in data:
            data['from_warehouse_id'] = data.get('fromWarehouseId') or 'wh-main'
        if 'from_warehouse_name' not in data:
            data['from_warehouse_name'] = data.get('fromWarehouseName') or 'Main Raw Material Warehouse'
        if 'from_location_code' not in data:
            data['from_location_code'] = data.get('fromLocationCode') or ''
        if 'to_warehouse_id' not in data:
            data['to_warehouse_id'] = data.get('toWarehouseId') or 'wh-scrap'
        if 'to_warehouse_name' not in data:
            data['to_warehouse_name'] = data.get('toWarehouseName') or 'Scrap & Rejection Yard'
        if 'to_location_code' not in data:
            data['to_location_code'] = data.get('toLocationCode') or ''
        if 'reason' not in data:
            data['reason'] = data.get('reason') or ''
        if not data.get('requested_by'):
            data['requested_by'] = data.get('requestedBy') or (getattr(request.user, 'name', '') or getattr(request.user, 'username', '')) or 'Store'
        if 'approved_by' not in data:
            data['approved_by'] = data.get('approvedBy') or (getattr(request.user, 'name', '') or getattr(request.user, 'username', ''))
        if 'status' not in data:
            data['status'] = data.get('status') or 'Completed'

        # the source warehouse must really hold what is moved
        lines = [_both_cases(x) for x in (data.get('items') or []) if isinstance(x, dict)]
        src = str(data.get('from_warehouse_id') or '').strip().lower()
        problems = []
        for itm in lines:
            qty = STK._f(STK.line_value(itm, 'quantity', 'transferQuantity'))
            code, name, _ = STK.resolve_code(itm)
            if qty <= 0 or not code:
                continue
            rows = list(STK.rows_for(code))
            here = sum(STK._f(r.quantity) for r in rows if r.warehouse_id.lower() == src)
            if qty > here + 1e-9:
                where = ', '.join(f"{r.warehouse_id}: {STK._f(r.quantity):g}" for r in rows if STK._f(r.quantity)) or 'none'
                problems.append(f"{name or code}: asked {qty:g}, in {data.get('from_warehouse_id')} {here:g} (stock by warehouse: {where})")
        if problems:
            return Response({'error': 'Not enough stock in the source warehouse: ' + '; '.join(problems)}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            serializer = self.get_serializer(data=data)
            serializer.is_valid(raise_exception=True)
            trn = serializer.save()
            for itm in lines:
                qty = STK._f(STK.line_value(itm, 'quantity', 'transferQuantity'))
                code, name, item = STK.resolve_code(itm)
                if qty <= 0 or not code:
                    continue
                STK.move(code, -qty, 'Stock Transfer Out', trn.transfer_number, warehouse_id=trn.from_warehouse_id, name=name,
                         date=trn.transfer_date, by=trn.requested_by, item=item)
                STK.move(code, qty, 'Stock Transfer In', trn.transfer_number, warehouse_id=trn.to_warehouse_id,
                         warehouse_name=trn.to_warehouse_name, name=name, date=trn.transfer_date, by=trn.requested_by, item=item)

        return Response(StockTransferSerializer(trn).data, status=status.HTTP_201_CREATED)


class StockAdjustmentViewSet(StockDocumentMixin, viewsets.ModelViewSet):
    stock_ref = 'adjustment_number'
    stock_types = ('Stock Adjustment',)
    queryset = StockAdjustment.objects.all().order_by('-created_at')
    serializer_class = StockAdjustmentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def create(self, request, *args, **kwargs):
        data = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        _drop_taken_number(data, StockAdjustment, 'adjustment_number', 'adjustmentNumber')
        if not data.get('id') and not data.get('adjustment_number') and not data.get('adjustmentNumber'):
            n = StockAdjustment.all_objects.count() + 1
            code = f"ADJ-2026-{n:04d}"
            while StockAdjustment.all_objects.filter(Q(id=code) | Q(adjustment_number=code)).exists():
                n += 1
                code = f"ADJ-2026-{n:04d}"
            data['id'] = code
            data['adjustment_number'] = code
        elif not data.get('id'):
            data['id'] = data.get('adjustment_number') or data.get('adjustmentNumber')

        if 'adjustment_number' not in data:
            data['adjustment_number'] = data.get('adjustmentNumber') or data.get('id')
        if 'adjustment_date' not in data:
            data['adjustment_date'] = data.get('adjustmentDate') or datetime.now().strftime('%Y-%m-%d')
        if 'warehouse_id' not in data:
            data['warehouse_id'] = data.get('warehouseId') or 'wh-main'
        if 'warehouse_name' not in data:
            data['warehouse_name'] = data.get('warehouseName') or 'Main Raw Material Warehouse'
        if 'location_code' not in data:
            data['location_code'] = data.get('locationCode') or ''
        if 'item_id' not in data:
            data['item_id'] = data.get('itemId') or ''
        if 'item_code' not in data:
            data['item_code'] = data.get('itemCode') or ''
        if 'item_name' not in data:
            data['item_name'] = data.get('itemName') or ''
        if 'system_quantity' not in data:
            data['system_quantity'] = float(data.get('systemQuantity') or 0)
        if 'physical_quantity' not in data:
            data['physical_quantity'] = float(data.get('physicalQuantity') or 0)
        if 'difference_quantity' not in data:
            diff = float(data.get('differenceQuantity') if 'differenceQuantity' in data else (data['physical_quantity'] - data['system_quantity']))
            data['difference_quantity'] = diff
        if 'unit_price' not in data:
            data['unit_price'] = float(data.get('unitPrice') or 0)
        if 'adjustment_value' not in data:
            data['adjustment_value'] = float(data.get('adjustmentValue') or (data['difference_quantity'] * data['unit_price']))
        if 'reason' not in data:
            data['reason'] = data.get('reason') or 'Damaged Stock'
        if 'remarks' not in data:
            data['remarks'] = data.get('remarks') or ''
        if 'approved_by' not in data:
            data['approved_by'] = data.get('approvedBy') or (getattr(request.user, 'name', '') or getattr(request.user, 'username', ''))
        if 'status' not in data:
            data['status'] = data.get('status') or 'Approved'

        # A count says what is physically in the warehouse: the change is counted against the SERVER's stock there
        # (the screen's "system quantity" can be out of date), and the ledger records that real change
        code, name, item = STK.resolve_code({'itemCode': data.get('item_code'), 'itemId': data.get('item_id'), 'itemName': data.get('item_name')})
        if not code:
            return Response({'error': 'Pick the item to adjust.'}, status=status.HTTP_400_BAD_REQUEST)
        wid = str(data.get('warehouse_id') or '').strip()
        rows = list(STK.rows_for(code))
        in_wh = [r for r in rows if r.warehouse_id.lower() == wid.lower()]
        if not in_wh and len(rows) == 1:
            wid, in_wh = rows[0].warehouse_id, rows                   # the item lives in one place: that is the one counted
        current = sum(STK._f(r.quantity) for r in in_wh)
        physical = STK._f(data.get('physical_quantity'))
        if physical < 0:
            return Response({'error': 'Physical quantity cannot be negative.'}, status=status.HTTP_400_BAD_REQUEST)
        diff = physical - current
        data.update({'item_code': code, 'item_name': name or data.get('item_name') or code, 'warehouse_id': wid or data.get('warehouse_id'),
                     'system_quantity': current, 'difference_quantity': diff,
                     'adjustment_value': diff * STK._f(data.get('unit_price'))})
        with transaction.atomic():
            serializer = self.get_serializer(data=data)
            serializer.is_valid(raise_exception=True)
            adj = serializer.save()
            if abs(diff) > 1e-9:
                # a shortfall is never more than this warehouse holds (physical >= 0), so it comes from here only
                STK.move(code, diff, 'Stock Adjustment', adj.adjustment_number, warehouse_id=adj.warehouse_id,
                         warehouse_name=adj.warehouse_name, name=adj.item_name, rate=adj.unit_price, date=adj.adjustment_date,
                         by=adj.approved_by, item=item)

        return Response(StockAdjustmentSerializer(adj).data, status=status.HTTP_201_CREATED)

