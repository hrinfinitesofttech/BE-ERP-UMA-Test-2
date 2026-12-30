from datetime import datetime
from rest_framework import serializers
from apps.core.base_serializers import UniversalModelSerializerMixin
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


class ItemCategorySerializer(serializers.ModelSerializer):
    categoryCode = serializers.CharField(source='code', read_only=True)
    categoryName = serializers.CharField(source='name', read_only=True)

    class Meta:
        model = ItemCategory
        fields = ['id', 'name', 'code', 'categoryCode', 'categoryName', 'description', 'parent_id', 'options',
                  'sort_order']


class UOMMasterSerializer(serializers.ModelSerializer):
    uomCode = serializers.CharField(source='code', read_only=True)
    uomName = serializers.CharField(source='name', read_only=True)

    class Meta:
        model = UOMMaster
        fields = ['id', 'name', 'code', 'uomCode', 'uomName', 'description']


class ItemMasterSerializer(serializers.ModelSerializer):
    itemCode = serializers.CharField(source='item_code', read_only=True)
    itemName = serializers.CharField(source='item_name', read_only=True)
    itemType = serializers.CharField(source='item_type', read_only=True)
    hsnSac = serializers.CharField(source='hsn_sac', read_only=True)
    gstRate = serializers.FloatField(source='gst_rate', read_only=True)
    minimumStock = serializers.FloatField(source='minimum_stock', read_only=True)
    maximumStock = serializers.FloatField(source='maximum_stock', read_only=True)
    reorderLevel = serializers.FloatField(source='reorder_level', read_only=True)
    standardCost = serializers.FloatField(source='unit_cost', read_only=True)
    currentStock = serializers.SerializerMethodField()
    current_stock = serializers.SerializerMethodField()

    def _stock_lookup(self):
        """
        When serialising a LIST of items, load every StockBalance once and look rows up in memory
        (was 2-4 queries per item -> thousands of queries for the item master list).
        Returns None for single-object serialisation so the original per-object queries are used.
        """
        from rest_framework.serializers import ListSerializer
        if not isinstance(self.parent, ListSerializer):
            return None
        root = self.parent
        cached = getattr(root, '_stock_lookup_cache', None)
        if cached is None:
            qs = StockBalance.objects.all()
            if not qs.ordered:
                qs = qs.order_by('pk')
            by_code, by_name = {}, {}
            # an item's stock is the SUM of its rows (one per warehouse), not just the first row
            for code, name, qty in qs.values_list('item_code', 'item_name', 'quantity'):
                k = (code or '').lower()
                by_code[k] = by_code.get(k, 0.0) + float(qty or 0)
                n = (name or '').lower()
                by_name[n] = by_name.get(n, 0.0) + float(qty or 0)
            cached = (by_code, by_name)
            root._stock_lookup_cache = cached
        return cached

    def get_currentStock(self, obj):
        lookup = self._stock_lookup()
        if lookup is not None:
            by_code, by_name = lookup
            if (obj.item_code or '').lower() in by_code:
                return float(by_code[(obj.item_code or '').lower()])
            qty = by_name.get((obj.item_name or '').lower())
            return float(qty) if qty is not None else 0.0
        from django.db.models import Sum
        rows = StockBalance.objects.filter(item_code__iexact=obj.item_code)
        if rows.exists():
            return float(rows.aggregate(s=Sum('quantity'))['s'] or 0)
        rows = StockBalance.objects.filter(item_name__iexact=obj.item_name)
        if rows.exists():
            return float(rows.aggregate(s=Sum('quantity'))['s'] or 0)
        return 0.0

    def get_current_stock(self, obj):
        return self.get_currentStock(obj)

    class Meta:
        model = ItemMaster
        fields = [
            'id',
            'item_code',
            'itemCode',
            'item_name',
            'itemName',
            'item_type',
            'itemType',
            'category',
            'sub_category',
            'description',
            'specification',
            'drawing_number',
            'brand_make',
            'base_name',
            'size',
            'material_grade',
            'variant',
            'thickness_mm',
            'length_mm',
            'width_mm',
            'storage_location',
            'alt_unit',
            'alt_factor',
            'hsn_sac',
            'hsnSac',
            'gst_rate',
            'gstRate',
            'uom',
            'minimum_stock',
            'minimumStock',
            'maximum_stock',
            'maximumStock',
            'reorder_level',
            'reorderLevel',
            'unit_cost',
            'standardCost',
            'currentStock',
            'current_stock',
            'status',
        ]
        # HSN is optional on the item form
        extra_kwargs = {'hsn_sac': {'allow_blank': True}}

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        mapping = {
            'itemCode': 'item_code',
            'itemName': 'item_name',
            'itemType': 'item_type',
            'hsnSac': 'hsn_sac',
            'gstRate': 'gst_rate',
            'unitCost': 'unit_cost',
            'standardRate': 'unit_cost',
            'standardCost': 'unit_cost',
            'minimumStock': 'minimum_stock',
            'maximumStock': 'maximum_stock',
            'reorderLevel': 'reorder_level',
            'drawingNumber': 'drawing_number',
            'brandMake': 'brand_make',
            'baseName': 'base_name',
            'materialGrade': 'material_grade',
            'thicknessMm': 'thickness_mm',
            'lengthMm': 'length_mm',
            'widthMm': 'width_mm',
            'storageLocation': 'storage_location',
            'altUnit': 'alt_unit',
            'altFactor': 'alt_factor',
        }
        for camel, snake in mapping.items():
            if camel in data and snake not in data:
                data[snake] = data.pop(camel)
        if not data.get('id') and data.get('item_code'):
            data['id'] = data['item_code']
        # a blank pick-list value means "not chosen": keep the model default instead of refusing the whole item
        for k in ('item_type', 'uom', 'status'):
            if k in data and not str(data.get(k) or '').strip():
                data.pop(k)
        # empty sizes are "not given", not an error
        for k in ('thickness_mm', 'length_mm', 'width_mm'):
            if k in data and str(data.get(k) if data.get(k) is not None else '').strip() == '':
                data[k] = None
        if 'alt_factor' in data and str(data.get('alt_factor') if data.get('alt_factor') is not None else '').strip() == '':
            data['alt_factor'] = 0
        return super().to_internal_value(data)


class WarehouseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Warehouse
        fields = [
            'id',
            'warehouse_code',
            'name',
            'warehouse_type',
            'location',
            'incharge',
            'status',
        ]

    def to_internal_value(self, data):
        # the Warehouse screen sends warehouseName / warehouseCode / managerName / address: map them, so the
        # warehouse is really saved (before, every warehouse added on screen was rejected and only lived in the browser)
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        for src, dst in (('warehouseName', 'name'), ('warehouse_name', 'name'), ('warehouseCode', 'warehouse_code'),
                         ('warehouseType', 'warehouse_type'), ('managerName', 'incharge'), ('address', 'location')):
            if data.get(src) and not data.get(dst):
                data[dst] = data[src]
        if self.instance is None:
            taken = lambda v: bool(v) and (Warehouse.all_objects.filter(id=v).exists() or Warehouse.all_objects.filter(warehouse_code=v).exists())
            code = data.get('warehouse_code') or data.get('id')
            if not code or taken(code):
                n = Warehouse.all_objects.count() + 1
                while taken(f'WH-{n:03d}'):
                    n += 1
                code = f'WH-{n:03d}'
            if not data.get('id') or taken(data.get('id')):
                data['id'] = code
            if not data.get('warehouse_code') or taken(data.get('warehouse_code')):
                data['warehouse_code'] = code
            if not data.get('name'):
                data['name'] = code
        return super().to_internal_value(data)

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        rep['warehouseName'] = instance.name
        rep['warehouseCode'] = instance.warehouse_code
        rep['managerName'] = instance.incharge
        rep['address'] = instance.location
        return rep


class WarehouseLocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = WarehouseLocation
        fields = ['id', 'warehouse_id', 'rack', 'bin', 'shelf', 'code']


class GoodsReceiptNoteSerializer(UniversalModelSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = GoodsReceiptNote
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        field_map = {
            'grnNumber': 'grn_number',
            'grnDate': 'date',
            'receiptDate': 'date',
            'projectId': 'project_id',
            'jobId': 'job_number',
            'jobNumber': 'job_number',
            'purchaseOrder': 'po_id',
            'purchaseOrderId': 'po_id',
            'poNumber': 'po_number',
            'poDate': 'po_date',
            'indentNumber': 'indent_number',
            'indentDate': 'indent_date',
            'supplier': 'supplier_id',
            'supplierId': 'supplier_id',
            'supplierName': 'supplier_name',
            'supplierAddress': 'supplier_address',
            'gateEntryNumber': 'gate_entry_number',
            'gateEntryNo': 'gate_entry_number',
            'gateEntryDate': 'gate_entry_date',
            'challanNumber': 'challan_number',
            'deliveryChallanNumber': 'delivery_challan_number',
            'challanDate': 'challan_date',
            'invoiceNumber': 'invoice_number',
            'invoiceDate': 'invoice_date',
            'billNumber': 'bill_number',
            'billNo': 'bill_number',
            'billDate': 'bill_date',
            'lrNumber': 'lr_number',
            'lrNo': 'lr_number',
            'vehicleNumber': 'vehicle_number',
            'transporterName': 'transporter_name',
            'authorized': 'authorized',
            'inspectionRequired': 'inspection_required',
            'grandTotal': 'grand_total',
            'preparedBy': 'prepared_by',
            'storeManager': 'store_manager',
            'inspectedBy': 'inspected_by',
            'hod': 'hod',
            'accountManager': 'account_manager',
            'warehouseId': 'warehouse_id',
            'warehouseName': 'warehouse_name',
            'totalReceivedValue': 'total_received_value',
            'receivedBy': 'received_by',
            'remarks': 'remarks',
        }
        for camel, snake in field_map.items():
            if camel in data and snake not in data:
                data[snake] = data.pop(camel)
        if not data.get('grn_number'):
            data['grn_number'] = data.get('id') or f"GRN-{int(datetime.now().timestamp())}"
        if not data.get('id'):
            data['id'] = data['grn_number']
        if not data.get('date'):
            data['date'] = datetime.now().date().isoformat()
        if not data.get('grn_date'):
            data['grn_date'] = data['date']
        if not data.get('delivery_challan_number') and data.get('challan_number'):
            data['delivery_challan_number'] = data['challan_number']
        if not data.get('challan_number') and data.get('delivery_challan_number'):
            data['challan_number'] = data['delivery_challan_number']
        if not data.get('bill_number') and data.get('invoice_number'):
            data['bill_number'] = data['invoice_number']
        if not data.get('invoice_number') and data.get('bill_number'):
            data['invoice_number'] = data['bill_number']
        if not data.get('grand_total') and data.get('total_received_value'):
            data['grand_total'] = data['total_received_value']
        if not data.get('total_received_value') and data.get('grand_total'):
            data['total_received_value'] = data['grand_total']
        if not data.get('remarks') and data.get('notes'):
            data['remarks'] = data['notes']
        if not data.get('notes') and data.get('remarks'):
            data['notes'] = data['remarks']
        if not data.get('supplier_name') and data.get('supplier_id'):
            try:
                from apps.purchase.models import Supplier
                s = Supplier.objects.filter(id=data['supplier_id']).first() or Supplier.objects.filter(vendor_code=data['supplier_id']).first()
                if s:
                    data['supplier_name'] = s.name
                    if not data.get('supplier_address'):
                        data['supplier_address'] = s.address
            except Exception:
                pass
        if not data.get('supplier_id'):
            import re as _re
            sname = str(data.get('supplier_name') or '').strip()
            if sname:
                try:
                    from apps.purchase.models import Supplier
                    s = Supplier.objects.filter(name__iexact=sname).first()
                    if s:
                        data['supplier_id'] = s.id
                    else:
                        slug = _re.sub(r'[^A-Z0-9]+', '-', sname.upper()).strip('-')[:36] or 'UNKNOWN'
                        data['supplier_id'] = f'SUP-MANUAL-{slug}'
                except Exception:
                    slug = _re.sub(r'[^A-Z0-9]+', '-', sname.upper()).strip('-')[:36] or 'UNKNOWN'
                    data['supplier_id'] = f'SUP-MANUAL-{slug}'
            else:
                data['supplier_id'] = 'SUP-MANUAL-UNKNOWN'
        if not data.get('supplier_name'):
            data['supplier_name'] = 'Valued Supplier'
        if not data.get('po_number') and data.get('po_id'):
            try:
                from apps.purchase.models import PurchaseOrder
                po = PurchaseOrder.objects.filter(id=data['po_id']).first()
                if po:
                    data['po_number'] = po.po_number
                    if not data.get('po_date'):
                        data['po_date'] = po.date
                    if not data.get('supplier_address') and getattr(po, 'supplier_address', ''):
                        data['supplier_address'] = po.supplier_address
            except Exception:
                pass
        if not data.get('po_number'):
            data['po_number'] = data.get('po_id') or 'PO-GEN'
        return super().to_internal_value(data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['grnNumber'] = instance.grn_number
        data['grnDate'] = str(instance.date) if instance.date else (instance.grn_date or '')
        data['receiptDate'] = str(instance.date) if instance.date else (instance.grn_date or '')
        data['projectId'] = instance.project_id
        data['jobId'] = instance.job_number
        data['jobNumber'] = instance.job_number
        data['poId'] = instance.po_id
        data['poNumber'] = instance.po_number
        data['poDate'] = instance.po_date
        data['indentNumber'] = instance.indent_number
        data['indentDate'] = instance.indent_date
        data['supplierId'] = instance.supplier_id
        data['supplierName'] = instance.supplier_name
        data['supplierAddress'] = instance.supplier_address
        data['gateEntryNumber'] = instance.gate_entry_number
        data['gateEntryDate'] = instance.gate_entry_date
        data['deliveryChallanNumber'] = instance.delivery_challan_number or instance.challan_number
        data['challanNumber'] = instance.challan_number or instance.delivery_challan_number
        data['challanDate'] = instance.challan_date
        data['invoiceNumber'] = instance.invoice_number or instance.bill_number
        data['billNumber'] = instance.bill_number or instance.invoice_number
        data['billDate'] = instance.bill_date or instance.invoice_date
        data['lrNumber'] = instance.lr_number
        data['vehicleNumber'] = instance.vehicle_number
        data['transporterName'] = instance.transporter_name
        data['receivedBy'] = instance.received_by
        data['warehouseId'] = instance.warehouse_id
        data['warehouseName'] = instance.warehouse_name
        data['totalReceivedValue'] = instance.total_received_value
        data['grandTotal'] = instance.grand_total or instance.total_received_value
        data['authorized'] = instance.authorized or 'Yes'
        data['inspectionRequired'] = instance.inspection_required or 'Yes'
        data['preparedBy'] = instance.prepared_by or 'EDP / PREPARED BY'
        data['storeManager'] = instance.store_manager or 'STORE MANAGER'
        data['inspectedBy'] = instance.inspected_by or 'INSPECTED BY'
        data['hod'] = instance.hod or 'H.O.D.'
        data['accountManager'] = instance.account_manager or 'ACCOUNT MANAGER'
        data['remarks'] = instance.remarks or instance.notes
        data['items'] = instance.items or []
        return data


class QCInspectionSerializer(UniversalModelSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = QCInspection
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        if 'grn' in data and not data.get('grn_id'):
            data['grn_id'] = data.pop('grn')
        grn_num = data.get('grn_number') or data.get('grnNumber') or data.get('grnId') or data.get('grn_id') or 'GRN-001'
        if not data.get('grn_number'):
            data['grn_number'] = grn_num
        if not data.get('grn_id'):
            data['grn_id'] = grn_num
        if not data.get('inspection_date'):
            data['inspection_date'] = data.get('inspectionDate') or datetime.now().date().isoformat()
        if not data.get('inspector'):
            data['inspector'] = data.get('inspectorName') or data.get('inspector_name') or 'Quality Inspector'
        if not data.get('overall_result'):
            data['overall_result'] = data.get('overallResult') or data.get('qcResult') or data.get('inspectionStatus') or data.get('status') or 'Pass'
        
        item_c = data.get('item_code') or data.get('itemCode') or 'MAT-QC-01'
        item_n = data.get('item_name') or data.get('itemName') or 'Inspection Item'
        data['item_code'] = item_c
        data['item_name'] = item_n
        lot_q = float(data.get('lot_quantity') or data.get('lotQuantity') or data.get('inspectedQuantity') or data.get('inspected_quantity') or 1)
        data['lot_quantity'] = lot_q
        samp_q = float(data.get('sample_size') or data.get('sampleSize') or data.get('sampleQuantity') or lot_q)
        data['sample_size'] = samp_q
        acc_q = float(data.get('accepted_quantity') or data.get('acceptedQuantity') or lot_q)
        data['accepted_quantity'] = acc_q
        rej_q = float(data.get('rejected_quantity') or data.get('rejectedQuantity') or 0)
        data['rejected_quantity'] = rej_q
        data['rejection_reason'] = data.get('rejection_reason') or data.get('rejectionReason') or ''

        if not data.get('items') or len(data.get('items', [])) == 0:
            data['items'] = [{
                'itemCode': item_c,
                'itemName': item_n,
                'inspectedQuantity': lot_q,
                'acceptedQuantity': acc_q,
                'rejectedQuantity': rej_q,
            }]
        if not data.get('id'):
            data['id'] = data.get('inspectionNumber') or data.get('inspection_number') or f"QC-{int(datetime.now().timestamp())}"
        return super().to_internal_value(data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['inspectionNumber'] = instance.id
        data['inspectionDate'] = instance.inspection_date
        data['grnNumber'] = instance.grn_number
        data['grnId'] = instance.grn_id
        data['inspectorName'] = instance.inspector
        data['overallResult'] = instance.overall_result
        data['qcResult'] = instance.overall_result
        data['remarks'] = instance.remarks
        data['rejectionReason'] = instance.rejection_reason
        data['itemCode'] = instance.item_code
        data['itemName'] = instance.item_name
        data['lotQuantity'] = instance.lot_quantity
        data['sampleSize'] = instance.sample_size
        data['acceptedQuantity'] = instance.accepted_quantity
        data['rejectedQuantity'] = instance.rejected_quantity

        items = instance.items if isinstance(instance.items, list) else []
        if items and len(items) > 0:
            first = items[0] if isinstance(items[0], dict) else {}
            if not data['itemCode']:
                data['itemCode'] = first.get('itemCode') or first.get('item_code') or ''
            if not data['itemName']:
                data['itemName'] = first.get('itemName') or first.get('item_name') or ''
            if not data['acceptedQuantity']:
                data['acceptedQuantity'] = first.get('acceptedQuantity') or first.get('acceptedQty') or first.get('quantity', 0)
            if not data['rejectedQuantity']:
                data['rejectedQuantity'] = first.get('rejectedQuantity') or first.get('rejectedQty', 0)
            data['supplierName'] = first.get('supplierName') or first.get('supplier_name', '')
            data['jobId'] = first.get('jobId') or first.get('job_id', 'General Stock')
        return data


class StockBalanceSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockBalance
        fields = '__all__'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        avail = float(instance.available_quantity or instance.quantity or 0)
        res = float(instance.reserved_quantity or 0)
        usable = max(0.0, avail - res)
        rate = float(instance.unit_rate or 0)
        data['itemId'] = instance.item_id
        data['itemCode'] = instance.item_code
        data['itemName'] = instance.item_name
        data['warehouseId'] = instance.warehouse_id
        data['warehouseName'] = instance.warehouse_name
        data['locationCode'] = instance.location
        data['availableQty'] = avail
        data['available_quantity'] = avail
        data['reservedQty'] = res
        data['reserved_quantity'] = res
        data['usableQty'] = usable
        data['usable_quantity'] = usable
        data['averageRate'] = rate
        data['unit_rate'] = rate
        data['stockValue'] = usable * rate
        data['total_value'] = avail * rate
        data['batchLot'] = getattr(instance, 'batch_lot', '') or 'HEAT-98421'
        return data


class StockReservationSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockReservation
        fields = '__all__'

    def to_internal_value(self, data):
        ret = data.copy() if hasattr(data, 'copy') else dict(data)
        if 'reservationNumber' in ret and 'reservation_number' not in ret:
            ret['reservation_number'] = ret.pop('reservationNumber')
        if 'projectId' in ret and 'project_id' not in ret:
            ret['project_id'] = ret.pop('projectId')
        if 'jobId' in ret and 'job_number' not in ret:
            ret['job_number'] = ret.pop('jobId')
        elif 'jobNumber' in ret and 'job_number' not in ret:
            ret['job_number'] = ret.pop('jobNumber')
        if 'itemId' in ret and 'item_id' not in ret:
            ret['item_id'] = ret.pop('itemId')
        if 'itemCode' in ret and 'item_code' not in ret:
            ret['item_code'] = ret.pop('itemCode')
        if 'itemName' in ret and 'item_name' not in ret:
            ret['item_name'] = ret.pop('itemName')
        if 'reservedQuantity' in ret and 'reserved_quantity' not in ret:
            ret['reserved_quantity'] = ret.pop('reservedQuantity')
        if 'reservedDate' in ret and 'reserved_date' not in ret:
            ret['reserved_date'] = ret.pop('reservedDate')
        elif 'createdAt' in ret and 'reserved_date' not in ret:
            ret['reserved_date'] = ret.pop('createdAt')
        if 'reservedBy' in ret and 'reserved_by' not in ret:
            ret['reserved_by'] = ret.pop('reservedBy')
        return super().to_internal_value(ret)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['reservationNumber'] = instance.reservation_number
        data['projectId'] = instance.project_id
        data['jobId'] = instance.job_number
        data['jobNumber'] = instance.job_number
        data['itemId'] = instance.item_id
        data['itemCode'] = instance.item_code
        data['itemName'] = instance.item_name
        data['reservedQuantity'] = instance.reserved_quantity
        data['reservedDate'] = instance.reserved_date
        data['createdAt'] = instance.reserved_date
        data['reservedBy'] = instance.reserved_by
        return data


class MaterialIssueSerializer(UniversalModelSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = MaterialIssue
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        field_map = {
            'issueNumber': 'issue_number',
            'issueDate': 'issue_date',
            'projectId': 'project_id',
            'project': 'project_id',
            'jobId': 'job_id',
            'jobNumber': 'job_number',
            'workOrderNumber': 'work_order_number',
            'workOrderId': 'work_order_id',
            'requestedBy': 'requested_by',
            'issuedTo': 'issued_to',
            'warehouseId': 'warehouse_id',
            'warehouseName': 'warehouse_name',
            'totalIssueValue': 'total_issue_value',
            'remarks': 'remarks',
            'notes': 'notes',
        }
        for camel, snake in field_map.items():
            if camel in data and snake not in data:
                data[snake] = data.pop(camel)
        if not data.get('issue_number'):
            data['issue_number'] = data.get('id') or f"ISS-{int(datetime.now().timestamp())}"
        if not data.get('id'):
            data['id'] = data['issue_number']
        if not data.get('issue_date'):
            data['issue_date'] = datetime.now().date().isoformat()
        if not data.get('job_number') and data.get('job_id'):
            data['job_number'] = data['job_id']
        if not data.get('job_id') and data.get('job_number'):
            data['job_id'] = data['job_number']
        if not data.get('work_order_number') and data.get('work_order_id'):
            data['work_order_number'] = data['work_order_id']
        if not data.get('work_order_id') and data.get('work_order_number'):
            data['work_order_id'] = data['work_order_number']
        if not data.get('requested_by') and data.get('issued_to'):
            data['requested_by'] = data['issued_to']
        if not data.get('issued_to'):
            data['issued_to'] = data.get('requested_by') or data.get('department') or 'Shop Floor'
        if not data.get('remarks') and data.get('notes'):
            data['remarks'] = data['notes']
        if not data.get('notes') and data.get('remarks'):
            data['notes'] = data['remarks']
        return super().to_internal_value(data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['issueNumber'] = instance.issue_number
        data['issueDate'] = instance.issue_date
        data['projectId'] = instance.project_id
        data['jobId'] = instance.job_id or instance.job_number
        data['jobNumber'] = instance.job_number or instance.job_id
        data['workOrderNumber'] = instance.work_order_number or instance.work_order_id
        data['bomNumber'] = instance.bom_number or ''
        data['bomRevision'] = instance.bom_revision or 'Rev-01'
        data['productionStage'] = instance.production_stage or ''
        data['requestedBy'] = instance.requested_by or instance.issued_to
        data['issuedTo'] = instance.issued_to
        data['issuedBy'] = instance.issued_by
        data['warehouseId'] = instance.warehouse_id
        data['warehouseName'] = instance.warehouse_name
        data['totalIssueValue'] = instance.total_issue_value
        data['remarks'] = instance.remarks or instance.notes
        return data


class MaterialReturnSerializer(serializers.ModelSerializer):
    class Meta:
        model = MaterialReturn
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        field_map = {
            'returnNumber': 'return_number',
            'returnDate': 'return_date',
            'projectId': 'project_id',
            'jobId': 'job_number',
            'jobNumber': 'job_number',
            'workOrderNumber': 'work_order_number',
            'materialIssueNumber': 'material_issue_number',
            'returnedBy': 'returned_by',
            'receivedBy': 'received_by',
            'warehouseId': 'warehouse_id',
            'warehouseName': 'warehouse_name',
            'totalReturnValue': 'total_return_value',
            'remarks': 'notes',
        }
        for camel, snake in field_map.items():
            if camel in data and snake not in data:
                data[snake] = data.pop(camel)
        if not data.get('return_number'):
            data['return_number'] = data.get('id') or f"RET-{int(datetime.now().timestamp())}"
        if not data.get('id'):
            data['id'] = data['return_number']
        if not data.get('return_date'):
            data['return_date'] = datetime.now().date().isoformat()
        return super().to_internal_value(data)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['returnNumber'] = instance.return_number
        data['returnDate'] = instance.return_date
        data['projectId'] = instance.project_id
        data['jobId'] = instance.job_number
        data['jobNumber'] = instance.job_number
        data['workOrderNumber'] = getattr(instance, 'work_order_number', '') or ''
        data['materialIssueNumber'] = getattr(instance, 'material_issue_number', '') or ''
        data['returnedBy'] = instance.returned_by
        data['receivedBy'] = getattr(instance, 'received_by', '')
        data['warehouseId'] = instance.warehouse_id
        data['warehouseName'] = getattr(instance, 'warehouse_name', 'Main Raw Material Warehouse')
        data['totalReturnValue'] = getattr(instance, 'total_return_value', 0)
        data['remarks'] = instance.notes
        return data


class StockLedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = StockLedgerEntry
        fields = [
            'id',
            'date',
            'transaction_type',
            'reference_number',
            'item_id',
            'item_code',
            'item_name',
            'warehouse_id',
            'inward_quantity',
            'outward_quantity',
            'closing_quantity',
            'unit_rate',
            'total_amount',
            'performed_by',
        ]


class ScrapEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = ScrapEntry
        fields = [
            'id',
            'scrap_number',
            'date',
            'source',
            'source_reference',
            'item_id',
            'item_code',
            'quantity',
            'uom',
            'disposal_method',
            'estimated_value',
            'status',
            'item_name',
            'job_id',
            'reason',
            'warehouse_id',
            'warehouse_name',
            'scrap_location',
            'remarks',
            'created_by',
        ]


class StockTransferSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockTransfer
        fields = '__all__'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['transferNumber'] = instance.transfer_number
        data['transferDate'] = instance.transfer_date
        data['fromWarehouseId'] = instance.from_warehouse_id
        data['fromWarehouseName'] = instance.from_warehouse_name
        data['fromLocationCode'] = instance.from_location_code
        data['toWarehouseId'] = instance.to_warehouse_id
        data['toWarehouseName'] = instance.to_warehouse_name
        data['toLocationCode'] = instance.to_location_code
        data['requestedBy'] = instance.requested_by
        data['approvedBy'] = instance.approved_by
        return data


class StockAdjustmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockAdjustment
        fields = '__all__'

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['adjustmentNumber'] = instance.adjustment_number
        data['adjustmentDate'] = instance.adjustment_date
        data['warehouseId'] = instance.warehouse_id
        data['warehouseName'] = instance.warehouse_name
        data['locationCode'] = instance.location_code
        data['itemId'] = instance.item_id
        data['itemCode'] = instance.item_code
        data['itemName'] = instance.item_name
        data['systemQuantity'] = instance.system_quantity
        data['physicalQuantity'] = instance.physical_quantity
        data['differenceQuantity'] = instance.difference_quantity
        data['unitPrice'] = instance.unit_price
        data['adjustmentValue'] = instance.adjustment_value
        data['approvedBy'] = instance.approved_by
        return data

