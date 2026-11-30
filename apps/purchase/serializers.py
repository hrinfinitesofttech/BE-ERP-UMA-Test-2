from datetime import datetime
from rest_framework import serializers
from apps.core.base_serializers import UniversalModelSerializerMixin
from .models import (
    Supplier,
    SupplierContact,
    PurchaseRequisition,
    RequestForQuotation,
    SupplierQuotation,
    QuotationComparison,
    PurchaseOrder,
    PurchaseReturn,
    MaterialRequirement,
)


class MaterialRequirementSerializer(serializers.ModelSerializer):
    class Meta:
        model = MaterialRequirement
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        field_map = {
            'projectId': 'project_id',
            'jobId': 'job_id',
            'jobNumber': 'job_number',
            'customerName': 'customer_name',
            'designJobId': 'design_job_id',
            'bomId': 'bom_id',
            'bomNumber': 'bom_number',
            'bomRevision': 'bom_revision',
            'partNumber': 'part_number',
            'itemCode': 'item_code',
            'itemName': 'item_name',
            'materialName': 'material_name',
            'unitOfMeasure': 'unit_of_measure',
            'requiredQuantity': 'required_quantity',
            'availableStock': 'available_stock',
            'reservedStock': 'reserved_stock',
            'onOrderQuantity': 'on_order_quantity',
            'shortageQuantity': 'shortage_quantity',
            'requiredByDate': 'required_by_date',
            'procurementType': 'procurement_type',
            'procurementStatus': 'procurement_status',
            'drawingNumber': 'drawing_number',
        }
        for camel, snake in field_map.items():
            if camel in data and snake not in data:
                data[snake] = data.pop(camel)
        if not data.get('item_name'):
            data['item_name'] = data.get('itemName') or data.get('material_name') or data.get('materialName') or data.get('name') or 'Required Material'
        if not data.get('unit_of_measure'):
            data['unit_of_measure'] = data.get('unit') or 'NOS'
        if 'required_quantity' not in data:
            data['required_quantity'] = float(data.get('quantity') or data.get('qty') or 1)
        return super().to_internal_value(data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        return {
            'id': ret.get('id'),
            'projectId': ret.get('project_id', ''),
            'jobId': ret.get('job_id', ''),
            'jobNumber': ret.get('job_number', '') or ret.get('job_id', ''),
            'customerName': ret.get('customer_name', ''),
            'designJobId': ret.get('design_job_id', ''),
            'bomId': ret.get('bom_id', ''),
            'bomNumber': ret.get('bom_number', ''),
            'bomRevision': ret.get('bom_revision', 'REV-01'),
            'partNumber': ret.get('part_number', ''),
            'itemCode': ret.get('item_code', ''),
            'itemName': ret.get('item_name', ''),
            'materialName': ret.get('material_name', ''),
            'specification': ret.get('specification', ''),
            'category': ret.get('category', 'Raw Material'),
            'requiredQuantity': ret.get('required_quantity', 0),
            'unitOfMeasure': ret.get('unit_of_measure', 'NOS'),
            'availableStock': ret.get('available_stock', 0),
            'reservedStock': ret.get('reserved_stock', 0),
            'onOrderQuantity': ret.get('on_order_quantity', 0),
            'shortageQuantity': ret.get('shortage_quantity', 0),
            'requiredByDate': ret.get('required_by_date', ''),
            'procurementType': ret.get('procurement_type', 'Purchase'),
            'procurementStatus': ret.get('procurement_status', 'Pending'),
            'drawingNumber': ret.get('drawing_number', ''),
            'status': ret.get('status', 'shortage'),
            'createdAt': ret.get('created_at', ''),
            'updatedAt': ret.get('updated_at', ''),
        }


class PurchaseRequisitionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PurchaseRequisition
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        if 'indentNumber' in data and 'pr_number' not in data:
            data['pr_number'] = data.pop('indentNumber')
        if 'indent_number' in data and 'pr_number' not in data:
            data['pr_number'] = data.pop('indent_number')
        if 'prNumber' in data and 'pr_number' not in data:
            data['pr_number'] = data.pop('prNumber')
        if not data.get('pr_number'):
            data['pr_number'] = data.get('id') or f"IND-{int(datetime.now().timestamp())}"
        if not data.get('id'):
            data['id'] = data['pr_number']
        if 'projectId' in data and 'project_id' not in data:
            data['project_id'] = data.pop('projectId')
        if 'project' in data and 'project_id' not in data:
            data['project_id'] = data.pop('project')
        if 'jobId' in data and 'job_code' not in data:
            data['job_code'] = data.pop('jobId')
        elif 'jobNumber' in data and 'job_code' not in data:
            data['job_code'] = data.pop('jobNumber')
        if 'requestedBy' in data and 'requested_by' not in data:
            data['requested_by'] = data.pop('requestedBy')
        if 'requisitionDate' in data and 'request_date' not in data:
            data['request_date'] = data.pop('requisitionDate')
        elif 'prDate' in data and 'request_date' not in data:
            data['request_date'] = data.pop('prDate')
        if 'requiredByDate' in data and 'required_by_date' not in data:
            data['required_by_date'] = data.pop('requiredByDate')
        elif 'requiredDate' in data and 'required_by_date' not in data:
            data['required_by_date'] = data.pop('requiredDate')
        if 'estimatedCost' in data and 'total_estimated_cost' not in data:
            data['total_estimated_cost'] = data.pop('estimatedCost')
        if 'approvedBy' in data and 'approved_by' not in data:
            data['approved_by'] = data.pop('approvedBy')
        return super().to_internal_value(data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        items = ret.get('items') or []
        return {
            'id': ret.get('id'),
            'prNumber': ret.get('pr_number', ''),
            'projectId': ret.get('project_id', ''),
            'jobId': ret.get('job_code', ''),
            'jobNumber': ret.get('job_code', ''),
            'bomId': f"BOM-{ret.get('job_code', '')}",
            'bomRevision': 'REV-01',
            'requestedBy': ret.get('requested_by', 'Purchase Admin'),
            'department': ret.get('department', 'Purchase / Planning'),
            'requisitionDate': ret.get('request_date', ''),
            'prDate': ret.get('request_date', ''),
            'requiredByDate': ret.get('required_by_date', ''),
            'priority': ret.get('priority', 'high'),
            'status': ret.get('status', 'Submitted'),
            'items': items,
            'totalItems': len(items) if isinstance(items, list) else 0,
            'estimatedCost': ret.get('total_estimated_cost', 0),
            'remarks': ret.get('remarks', ''),
            'approvedBy': ret.get('approved_by'),
            'createdAt': ret.get('created_at', ''),
            'updatedAt': ret.get('updated_at', ''),
        }


class RequestForQuotationSerializer(serializers.ModelSerializer):
    class Meta:
        model = RequestForQuotation
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        if 'rfqNumber' in data and 'rfq_number' not in data:
            data['rfq_number'] = data.pop('rfqNumber')
        if 'prId' in data and 'pr_id' not in data:
            data['pr_id'] = data.pop('prId')
        if 'rfqDate' in data and 'rfq_date' not in data:
            data['rfq_date'] = data.pop('rfqDate')
        if 'dueDate' in data and 'due_date' not in data:
            data['due_date'] = data.pop('dueDate')
        if 'invitedSuppliers' in data and 'suppliers' not in data:
            data['suppliers'] = data.pop('invitedSuppliers')
        if 'termsAndConditions' in data and 'terms_and_conditions' not in data:
            data['terms_and_conditions'] = data.pop('termsAndConditions')

        # Map camelCase to snake_case direct model fields
        if 'supplierId' in data and 'supplier_id' not in data:
            data['supplier_id'] = data.get('supplierId') or ''
        if 'supplierName' in data and 'supplier_name' not in data:
            data['supplier_name'] = data.get('supplierName') or ''
        if 'supplierMobile' in data and 'supplier_mobile' not in data:
            data['supplier_mobile'] = data.get('supplierMobile') or ''
        if 'supplierEmail' in data and 'supplier_email' not in data:
            data['supplier_email'] = data.get('supplierEmail') or ''
        if 'supplierAddress' in data and 'supplier_address' not in data:
            data['supplier_address'] = data.get('supplierAddress') or ''
        if 'supplierGstin' in data and 'supplier_gstin' not in data:
            data['supplier_gstin'] = data.get('supplierGstin') or ''
        if 'projectId' in data and 'project_id' not in data:
            data['project_id'] = data.get('projectId') or ''
        if 'specialNote' in data and 'special_note' not in data:
            data['special_note'] = data.get('specialNote') or ''
        if 'deliveryLocation' in data and 'delivery_location' not in data:
            data['delivery_location'] = data.get('deliveryLocation') or 'RAJPUR'

        # Also capture vendor and inquiry metadata inside suppliers JSONField for robust redundancy
        vendor_meta = {
            'supplierId': data.get('supplier_id') or data.get('supplierId', ''),
            'supplierName': data.get('supplier_name') or data.get('supplierName', ''),
            'supplierMobile': data.get('supplier_mobile') or data.get('supplierMobile', ''),
            'supplierEmail': data.get('supplier_email') or data.get('supplierEmail', ''),
            'supplierAddress': data.get('supplier_address') or data.get('supplierAddress', ''),
            'supplierGstin': data.get('supplier_gstin') or data.get('supplierGstin', ''),
            'projectId': data.get('project_id') or data.get('projectId', data.get('pr_id', '')),
            'subject': data.get('subject', 'Material Purchase Requirement'),
            'specialNote': data.get('special_note') or data.get('specialNote', ''),
            'buyer': data.get('buyer', 'Uma Technofab.'),
            'taxes': data.get('taxes', 'AS APPLICABLE.'),
            'shipTo': data.get('shipTo', 'LOCAL'),
            'deliveryLocation': data.get('delivery_location') or data.get('deliveryLocation', 'RAJPUR'),
            'pageNo': data.get('pageNo', 'PAGE NO: 1 OF 1'),
            'terms': data.get('terms', []),
        }
        raw_supps = data.get('suppliers') or []
        if isinstance(raw_supps, list):
            if len(raw_supps) == 0:
                data['suppliers'] = [vendor_meta]
            elif isinstance(raw_supps[0], dict):
                raw_supps[0].update(vendor_meta)
                data['suppliers'] = raw_supps
            else:
                data['suppliers'] = [vendor_meta] + raw_supps
        else:
            data['suppliers'] = [vendor_meta]

        # Pop transient UI-only non-model fields before super().to_internal_value
        non_model_fields = [
            'supplierId', 'supplierName', 'supplierMobile', 'supplierEmail',
            'supplierAddress', 'supplierGstin', 'projectId', 'specialNote',
            'buyer', 'taxes', 'shipTo', 'deliveryLocation',
            'pageNo', 'terms', 'signatory', 'prNumber', 'surcharges'
        ]
        for ef in non_model_fields:
            data.pop(ef, None)

        return super().to_internal_value(data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        items = ret.get('items') or []
        suppliers = ret.get('suppliers') or []

        vendor_data = {}
        if isinstance(suppliers, list) and len(suppliers) > 0 and isinstance(suppliers[0], dict):
            vendor_data = suppliers[0]
        elif isinstance(suppliers, dict):
            vendor_data = suppliers

        supp_name = ret.get('supplier_name') or vendor_data.get('supplierName', '')
        supp_id = ret.get('supplier_id') or vendor_data.get('supplierId', '')
        supp_mobile = ret.get('supplier_mobile') or vendor_data.get('supplierMobile', '')
        supp_email = ret.get('supplier_email') or vendor_data.get('supplierEmail', '')
        supp_addr = ret.get('supplier_address') or vendor_data.get('supplierAddress', '')
        supp_gstin = ret.get('supplier_gstin') or vendor_data.get('supplierGstin', '')
        proj_id = ret.get('project_id') or vendor_data.get('projectId', ret.get('pr_id', ''))
        subj = ret.get('subject') or vendor_data.get('subject', 'Material Purchase Requirement')
        spec_note = ret.get('special_note') or vendor_data.get('specialNote', '')
        deliv_loc = ret.get('delivery_location') or vendor_data.get('deliveryLocation', 'RAJPUR')

        return {
            'id': ret.get('id'),
            'rfqNumber': ret.get('rfq_number', ''),
            'rfq_number': ret.get('rfq_number', ''),
            'prId': ret.get('pr_id', ''),
            'prNumber': ret.get('pr_id', ''),
            'rfqDate': ret.get('rfq_date', ''),
            'rfq_date': ret.get('rfq_date', ''),
            'dueDate': ret.get('due_date', ''),
            'due_date': ret.get('due_date', ''),
            'invitedSuppliers': suppliers,
            'suppliers': suppliers,
            'items': items,
            'status': ret.get('status', 'Sent to Suppliers'),
            'termsAndConditions': ret.get('terms_and_conditions', ''),
            'issuedBy': 'Purchase Team',
            'createdAt': ret.get('created_at', ''),
            # Vendor and Inquiry Specific Fields (available in both camelCase and snake_case):
            'supplierId': supp_id,
            'supplier_id': supp_id,
            'supplierName': supp_name,
            'supplier_name': supp_name,
            'supplierMobile': supp_mobile,
            'supplier_mobile': supp_mobile,
            'supplierEmail': supp_email,
            'supplier_email': supp_email,
            'supplierAddress': supp_addr,
            'supplier_address': supp_addr,
            'supplierGstin': supp_gstin,
            'supplier_gstin': supp_gstin,
            'projectId': proj_id,
            'project_id': proj_id,
            'subject': subj,
            'specialNote': spec_note,
            'special_note': spec_note,
            'buyer': vendor_data.get('buyer', 'Uma Technofab.'),
            'taxes': vendor_data.get('taxes', 'AS APPLICABLE.'),
            'shipTo': vendor_data.get('shipTo', 'LOCAL'),
            'deliveryLocation': deliv_loc,
            'delivery_location': deliv_loc,
            'pageNo': vendor_data.get('pageNo', 'PAGE NO: 1 OF 1'),
            'terms': vendor_data.get('terms', []),
        }


class SupplierQuotationSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierQuotation
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        if 'quotationNumber' in data and 'quotation_number' not in data:
            data['quotation_number'] = data.pop('quotationNumber')
        if 'rfqId' in data and 'rfq_id' not in data:
            data['rfq_id'] = data.pop('rfqId')
        if 'supplierId' in data and 'supplier_id' not in data:
            data['supplier_id'] = data.pop('supplierId')
        if 'supplierName' in data and 'supplier_name' not in data:
            data['supplier_name'] = data.pop('supplierName')
        if 'quotationDate' in data and 'date' not in data:
            data['date'] = data.pop('quotationDate')
        if 'validityDate' in data and 'valid_until' not in data:
            data['valid_until'] = data.pop('validityDate')
        elif 'validUntil' in data and 'valid_until' not in data:
            data['valid_until'] = data.pop('validUntil')
        if 'subTotal' in data and 'sub_total' not in data:
            data['sub_total'] = data.pop('subTotal')
        if 'taxTotal' in data and 'tax_amount' not in data:
            data['tax_amount'] = data.pop('taxTotal')
        elif 'taxAmount' in data and 'tax_amount' not in data:
            data['tax_amount'] = data.pop('taxAmount')
        if 'grandTotal' in data and 'grand_total' not in data:
            data['grand_total'] = data.pop('grandTotal')
        if 'paymentTerms' in data and 'payment_terms' not in data:
            data['payment_terms'] = data.pop('paymentTerms')
        if 'deliveryLeadTime' in data and 'delivery_lead_time' not in data:
            data['delivery_lead_time'] = data.pop('deliveryLeadTime')
        if 'additionalCharges' in data and 'additional_charges' not in data:
            data['additional_charges'] = data.pop('additionalCharges')
        for camel, snake in (('supplierQuotationRef', 'supplier_quotation_ref'), ('supplierQuotationNumber', 'supplier_quotation_ref'),
                             ('rfqNumber', 'rfq_number'), ('deliveryTerms', 'delivery_terms'), ('leadTimeDays', 'lead_time_days'),
                             ('technicalStatus', 'technical_status'), ('recordedBy', 'recorded_by'), ('approvedBy', 'approved_by')):
            if camel in data and snake not in data:
                data[snake] = data.pop(camel)
            elif camel in data:
                data.pop(camel)
        if 'lead_time_days' in data:
            try:
                data['lead_time_days'] = int(float(data['lead_time_days'] or 0))
            except (TypeError, ValueError):
                data['lead_time_days'] = 0
        return super().to_internal_value(data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        return {
            'id': ret.get('id'),
            'quotationNumber': ret.get('quotation_number', ''),
            'rfqId': ret.get('rfq_id', ''),
            'rfqNumber': ret.get('rfq_number') or ret.get('rfq_id', ''),
            'supplierId': ret.get('supplier_id', ''),
            'supplierName': ret.get('supplier_name', ''),
            'supplierQuotationRef': ret.get('supplier_quotation_ref') or ret.get('quotation_number', ''),
            'quotationDate': ret.get('date', ''),
            'validityDate': ret.get('valid_until', ''),
            'items': ret.get('items') or [],
            'additionalCharges': ret.get('additional_charges') or [],
            'subTotal': ret.get('sub_total', 0),
            'taxTotal': ret.get('tax_amount', 0),
            'grandTotal': ret.get('grand_total', 0),
            'paymentTerms': ret.get('payment_terms', ''),
            'deliveryTerms': ret.get('delivery_terms') or '',
            'leadTimeDays': ret.get('lead_time_days') or 0,
            'status': ret.get('status', 'Received'),
            'technicalStatus': ret.get('technical_status') or '',
            'recordedBy': ret.get('recorded_by') or '',
            'approvedBy': ret.get('approved_by') or '',
            'createdAt': ret.get('created_at', ''),
        }


class SupplierContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierContact
        fields = [
            'id',
            'supplier_id',
            'name',
            'designation',
            'department',
            'mobile',
            'email',
            'is_primary',
        ]


class SupplierSerializer(UniversalModelSerializerMixin, serializers.ModelSerializer):
    contacts = SupplierContactSerializer(many=True, read_only=True)

    class Meta:
        model = Supplier
        fields = '__all__'


    def validate_gstin(self, value):
        """A mistyped GSTIN is caught here, not when the e-invoice / return is rejected by the portal."""
        value = (value or '').strip().upper()
        if value:
            from apps.accounting.gst_tools import validate_gstin
            r = validate_gstin(value)
            if not r['valid']:
                raise serializers.ValidationError(f'GSTIN is not correct: {r["reason"]}')
        return value

    def validate_pan(self, value):
        value = (value or '').strip().upper()
        if value:
            from apps.accounting.gst_tools import validate_pan
            r = validate_pan(value)
            if not r['valid']:
                raise serializers.ValidationError(f'PAN is not correct: {r["reason"]}')
        return value

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        field_map = {
            'supplierCode': 'supplier_code',
            'vendorCode': 'vendor_code',
            'supplierName': 'name',
            'contactPerson': 'contact_person',
            'pinCode': 'pincode',
            'panNumber': 'pan',
            'bankName': 'bank_name',
            'bankAccountNumber': 'bank_account_number',
            'ifscCode': 'ifsc_code',
            'creditDays': 'credit_period_days',
            'creditPeriodDays': 'credit_period_days',
            'msmeNumber': 'msme_number',
            'msmeRegistered': 'msme_registered',
        }
        for camel, snake in field_map.items():
            if camel in data and snake not in data:
                data[snake] = data.pop(camel)
        if not data.get('vendor_code'):
            data['vendor_code'] = data.get('supplier_code') or data.get('supplierCode') or data.get('id') or f"SUP-{int(datetime.now().timestamp())}"
        if not data.get('supplier_code'):
            data['supplier_code'] = data['vendor_code']
        if not data.get('name'):
            data['name'] = data.get('supplierName') or data.get('supplier_name') or data.get('companyName') or data.get('company_name') or 'Supplier Co'
        if not data.get('contact_person'):
            data['contact_person'] = data.get('contactPerson') or data.get('name') or 'Contact Person'
        if 'phone' in data and not data.get('mobile'):
            data['mobile'] = data.get('phone')
        if not data.get('mobile'):
            data['mobile'] = data.get('phone') or ''
        if not data.get('id'):
            data['id'] = data.get('vendor_code') or f"SUP-{int(datetime.now().timestamp())}"
        if self.instance is None:
            # a new supplier must never fail because the screen guessed a code that is already used (e.g. after a delete,
            # or two suppliers added in the same second): give it the next free SUP-YYYY-NNN instead
            taken = lambda v: Supplier.all_objects.filter(id=v).exists() or Supplier.all_objects.filter(vendor_code=v).exists()
            if taken(data['id']) or taken(data['vendor_code']):
                n, year = Supplier.all_objects.count() + 1, datetime.now().year
                while taken(f"SUP-{year}-{n:03d}"):
                    n += 1
                code = f"SUP-{year}-{n:03d}"
                data['id'] = data['vendor_code'] = code
                if data.get('supplier_code') in ('', None) or taken(data.get('supplier_code')):
                    data['supplier_code'] = code
        return super().to_internal_value(data)

    def to_representation(self, instance):
        rep = super().to_representation(instance)
        rep['supplierCode'] = instance.supplier_code or instance.vendor_code
        rep['vendorCode'] = instance.vendor_code
        rep['supplierName'] = instance.name
        rep['contactPerson'] = instance.contact_person
        rep['pinCode'] = instance.pincode
        rep['panNumber'] = instance.pan
        rep['bankName'] = instance.bank_name
        rep['bankAccountNumber'] = instance.bank_account_number
        rep['ifscCode'] = instance.ifsc_code
        rep['creditDays'] = instance.credit_period_days
        rep['creditPeriodDays'] = instance.credit_period_days
        rep['msmeNumber'] = instance.msme_number
        rep['msmeRegistered'] = instance.msme_registered
        rep['notes'] = instance.notes
        return rep


class QuotationComparisonSerializer(serializers.ModelSerializer):
    class Meta:
        model = QuotationComparison
        fields = [
            'id',
            'rfq_id',
            'comparison_date',
            'items',
            'supplier_quotations',
            'recommended_supplier_id',
            'recommended_supplier_name',
            'recommendation_reason',
            'prepared_by',
            'approved_by',
            'status',
        ]


class PurchaseOrderSerializer(UniversalModelSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = PurchaseOrder
        fields = '__all__'

    def to_internal_value(self, data):
        data = data.copy() if hasattr(data, 'copy') else dict(data)
        field_map = {
            'poNumber': 'po_number',
            'revisionNumber': 'revision_number',
            'poDate': 'date',
            'prNumber': 'pr_number',
            'indentNumber': 'indent_number',
            'supplierId': 'supplier_id',
            'supplierName': 'supplier_name',
            'contactPerson': 'contact_person',
            'supplierGstin': 'supplier_gstin',
            'supplierAddress': 'supplier_address',
            'projectId': 'project_id',
            'jobId': 'job_code',
            'jobCode': 'job_code',
            'jobNumber': 'job_code',
            'deliveryDate': 'delivery_date',
            'expectedDeliveryDate': 'delivery_date',
            'paymentTerms': 'payment_terms',
            'subTotal': 'sub_total',
            'subtotal': 'sub_total',
            'discountAmount': 'discount_amount',
            'taxAmount': 'tax_amount',
            'taxTotal': 'tax_amount',
            'grandTotal': 'grand_total',
            'totalAmount': 'grand_total',
            'preparedBy': 'prepared_by',
            'createdBy': 'prepared_by',
            'approvedBy': 'approved_by',
        }
        for camel, snake in field_map.items():
            if camel in data and snake not in data:
                data[snake] = data.pop(camel)

        if 'supplier' in data and 'supplier_id' not in data:
            data['supplier_id'] = data.pop('supplier')
        if 'indent' in data and 'indent_id' not in data:
            data['indent_id'] = data.pop('indent')
        if 'additionalCharges' in data and 'additional_charges' not in data:
            data['additional_charges'] = data.pop('additionalCharges')

        if data.get('supplier_id'):
            try:
                from .models import Supplier
                s = Supplier.objects.filter(id=data['supplier_id']).first() or Supplier.objects.filter(vendor_code=data['supplier_id']).first()
                if s:
                    if not data.get('supplier_name') or data.get('supplier_name') == 'Supplier':
                        data['supplier_name'] = s.name
                    if not data.get('contact_person'):
                        data['contact_person'] = s.contact_person
                    if not data.get('supplier_gstin'):
                        data['supplier_gstin'] = s.gstin
                    if not data.get('supplier_address'):
                        data['supplier_address'] = s.address
            except Exception:
                pass

        if not data.get('po_number') or data.get('po_number') == '-':
            from .models import PurchaseOrder
            try:
                count = PurchaseOrder.objects.count() + 1
            except Exception:
                count = 1
            data['po_number'] = data.get('id') if (data.get('id') and str(data.get('id')).startswith('PO-')) else f"PO-{datetime.now().year}-{count:04d}"
        if not data.get('id'):
            data['id'] = data['po_number']
        if not data.get('date'):
            data['date'] = datetime.now().strftime('%Y-%m-%d')
        if not data.get('delivery_date'):
            data['delivery_date'] = datetime.now().strftime('%Y-%m-%d')
        if not data.get('prepared_by'):
            data['prepared_by'] = 'Admin User'
        if not data.get('supplier_id'):
            data['supplier_id'] = 'SUP-001'
        if not data.get('supplier_name'):
            data['supplier_name'] = 'Supplier'
        if not data.get('revision_number'):
            data['revision_number'] = 'Rev-00'
        elif isinstance(data.get('revision_number'), int):
            data['revision_number'] = f"Rev-{data['revision_number']:02d}"

        return super().to_internal_value(data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        items = ret.get('items') or []

        # Resolve supplier phone and email
        supplier_mobile = ''
        supplier_email = ''
        if ret.get('supplier_id'):
            try:
                from .models import Supplier
                s = Supplier.objects.filter(id=ret['supplier_id']).first() or Supplier.objects.filter(vendor_code=ret['supplier_id']).first() or Supplier.objects.filter(name__iexact=ret.get('supplier_name', '')).first()
                if s:
                    supplier_mobile = s.mobile or s.phone or ''
                    supplier_email = s.email or ''
            except Exception:
                pass

        resolved_po_num = ret.get('po_number') or ret.get('id') or 'PO-2026-0001'
        return {
            'id': ret.get('id') or resolved_po_num,
            'poNumber': resolved_po_num,
            'po_number': resolved_po_num,
            'revisionNumber': ret.get('revision_number', 'Rev-00'),
            'date': ret.get('date', ''),
            'poDate': ret.get('date', ''),
            'prNumber': ret.get('pr_number', '') or ret.get('indent_number', ''),
            'indentNumber': ret.get('indent_number', '') or ret.get('pr_number', ''),
            'supplierId': ret.get('supplier_id', ''),
            'supplierName': ret.get('supplier_name', ''),
            'supplierMobile': supplier_mobile,
            'supplierEmail': supplier_email,
            'contactPerson': ret.get('contact_person', ''),
            'supplierGstin': ret.get('supplier_gstin', '24AAAAA0000A1Z5'),
            'supplierAddress': ret.get('supplier_address', ''),
            'projectId': ret.get('project_id') or 'PRJ-2026-0001',
            'jobId': ret.get('job_code') or 'JOB-2026-001',
            'jobCode': ret.get('job_code') or 'JOB-2026-001',
            'jobNumber': ret.get('job_code') or 'JOB-2026-001',
            'deliveryDate': ret.get('delivery_date', ''),
            'expectedDeliveryDate': ret.get('delivery_date', ''),
            'paymentTerms': ret.get('payment_terms', '30 Days Credit after GRN'),
            'deliveryTerms': 'FOR Destination (Uma Techno Fab GIDC Works)',
            'dispatchMode': 'By Road Truck',
            'currency': 'INR',
            'items': items,
            'additionalCharges': ret.get('additional_charges') or [],
            'subTotal': ret.get('sub_total', 0),
            'discountAmount': ret.get('discount_amount', 0),
            'taxAmount': ret.get('tax_amount', 0),
            'taxTotal': ret.get('tax_amount', 0),
            'freightCharges': 0,
            'grandTotal': ret.get('grand_total', 0),
            'status': ret.get('status', 'Submitted'),
            'approvalTier': 'Tier 1 - Executive',
            'specialInstructions': 'Test certificates (MTC) required along with material delivery.',
            'preparedBy': ret.get('prepared_by', 'Admin User'),
            'createdBy': ret.get('prepared_by', 'Admin User'),
            'approvedBy': ret.get('approved_by'),
            'createdAt': ret.get('created_at', ''),
            'updatedAt': ret.get('updated_at', ''),
        }


class PurchaseReturnSerializer(serializers.ModelSerializer):
    class Meta:
        model = PurchaseReturn
        fields = [
            'id',
            'return_number',
            'po_id',
            'po_number',
            'grn_id',
            'grn_number',
            'supplier_id',
            'supplier_name',
            'date',
            'reason',
            'items',
            'total_amount',
            'status',
            'debit_note_number',
        ]
