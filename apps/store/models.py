from apps.core.softdelete import SoftDeleteModel
from django.db import models


class ItemCategory(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=50, unique=True)
    description = models.TextField(blank=True, default='')
    # a main category has no parent; a sub-category names its main category's id
    parent_id = models.CharField(max_length=64, blank=True, default='')
    # the types / sizes of a sub-category ("2mm, 3mm" or "HR Sheet, CR Sheet"), one per line
    options = models.TextField(blank=True, default='')
    sort_order = models.IntegerField(default=0)

    class Meta:
        verbose_name = 'Item Category'
        verbose_name_plural = 'Item Categories'

    def __str__(self):
        return f"{self.code} - {self.name}"


class UOMMaster(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, unique=True)
    description = models.TextField(blank=True, default='')

    def __str__(self):
        return self.code


class ItemMaster(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    item_code = models.CharField(max_length=64, unique=True)
    item_name = models.CharField(max_length=200)
    item_type = models.CharField(max_length=100, default='Raw Material')
    category = models.CharField(max_length=100)
    sub_category = models.CharField(max_length=100, blank=True, default='')
    description = models.TextField(blank=True, default='')
    specification = models.TextField(blank=True, default='')
    drawing_number = models.CharField(max_length=100, blank=True, default='')
    brand_make = models.CharField(max_length=100, blank=True, default='')
    # the parts of the name, as the store item list (Excel) gives them; item_name is made from them
    base_name = models.CharField(max_length=200, blank=True, default='')
    size = models.CharField(max_length=120, blank=True, default='')
    material_grade = models.CharField(max_length=60, blank=True, default='')
    variant = models.CharField(max_length=60, blank=True, default='')          # type / size from the sub-category
    thickness_mm = models.FloatField(null=True, blank=True)
    length_mm = models.FloatField(null=True, blank=True)
    width_mm = models.FloatField(null=True, blank=True)
    storage_location = models.CharField(max_length=100, blank=True, default='')
    # a second unit: 1 alt_unit = alt_factor x uom (1 Sheet = 176.6 KG, 1 Packet = 2.5 KG)
    alt_unit = models.CharField(max_length=20, blank=True, default='')
    alt_factor = models.FloatField(default=0)
    hsn_sac = models.CharField(max_length=50, default='7219')
    gst_rate = models.FloatField(default=18.0)
    uom = models.CharField(max_length=30, default='Kg')
    minimum_stock = models.FloatField(default=0)
    maximum_stock = models.FloatField(default=0)
    reorder_level = models.FloatField(default=0)
    unit_cost = models.FloatField(default=0)
    status = models.CharField(max_length=30, default='Active')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.item_code} - {self.item_name}"


class Warehouse(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    warehouse_code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=200)
    warehouse_type = models.CharField(max_length=100, default='Main Store')
    location = models.CharField(max_length=200, default='Makarpura Unit 1')
    incharge = models.CharField(max_length=150, default='')
    status = models.CharField(max_length=30, default='Active')

    def __str__(self):
        return f"{self.warehouse_code} - {self.name}"


class WarehouseLocation(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    warehouse_id = models.CharField(max_length=64)
    rack = models.CharField(max_length=50)
    bin = models.CharField(max_length=50)
    shelf = models.CharField(max_length=50, blank=True, default='')
    code = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.code


class GoodsReceiptNote(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    grn_number = models.CharField(max_length=64, unique=True)
    date = models.CharField(max_length=50)
    grn_date = models.CharField(max_length=50, blank=True, default='')
    po_id = models.CharField(max_length=64, blank=True, default='')
    po_number = models.CharField(max_length=64, blank=True, default='')
    po_date = models.CharField(max_length=50, blank=True, default='')
    indent_number = models.CharField(max_length=100, blank=True, default='')
    indent_date = models.CharField(max_length=50, blank=True, default='')
    project_id = models.CharField(max_length=64, blank=True, default='')
    job_number = models.CharField(max_length=64, blank=True, default='')
    supplier_id = models.CharField(max_length=64)
    supplier_name = models.CharField(max_length=200)
    supplier_address = models.TextField(blank=True, default='')
    gate_entry_number = models.CharField(max_length=100, blank=True, default='')
    gate_entry_date = models.CharField(max_length=50, blank=True, default='')
    challan_number = models.CharField(max_length=100, blank=True, default='')
    delivery_challan_number = models.CharField(max_length=100, blank=True, default='')
    challan_date = models.CharField(max_length=50, blank=True, default='')
    invoice_number = models.CharField(max_length=100, blank=True, default='')
    invoice_date = models.CharField(max_length=50, blank=True, default='')
    bill_number = models.CharField(max_length=100, blank=True, default='')
    bill_date = models.CharField(max_length=50, blank=True, default='')
    lr_number = models.CharField(max_length=100, blank=True, default='')
    vehicle_number = models.CharField(max_length=50, blank=True, default='')
    transporter_name = models.CharField(max_length=150, blank=True, default='')
    received_by = models.CharField(max_length=150)
    warehouse_id = models.CharField(max_length=64, default='wh-main')
    warehouse_name = models.CharField(max_length=200, blank=True, default='Main Raw Material Warehouse')
    total_received_value = models.FloatField(default=0)
    grand_total = models.FloatField(default=0)
    authorized = models.CharField(max_length=50, blank=True, default='Yes')
    inspection_required = models.CharField(max_length=50, blank=True, default='Yes')
    prepared_by = models.CharField(max_length=150, blank=True, default='EDP / PREPARED BY')
    store_manager = models.CharField(max_length=150, blank=True, default='STORE MANAGER')
    inspected_by = models.CharField(max_length=150, blank=True, default='INSPECTED BY')
    hod = models.CharField(max_length=150, blank=True, default='H.O.D.')
    account_manager = models.CharField(max_length=150, blank=True, default='ACCOUNT MANAGER')
    items = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=50, default='Accepted') # Draft, Received, Inspection Pending, Accepted, Rejected
    qc_status = models.CharField(max_length=50, default='Pass') # Pass, Fail, Pending
    notes = models.TextField(blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.grn_number} from {self.supplier_name}"


class QCInspection(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    grn_id = models.CharField(max_length=64)
    grn_number = models.CharField(max_length=64)
    inspection_date = models.CharField(max_length=50)
    inspector = models.CharField(max_length=150)
    item_code = models.CharField(max_length=64, blank=True, default='')
    item_name = models.CharField(max_length=200, blank=True, default='')
    lot_quantity = models.FloatField(default=0)
    sample_size = models.FloatField(default=0)
    accepted_quantity = models.FloatField(default=0)
    rejected_quantity = models.FloatField(default=0)
    items = models.JSONField(default=list, blank=True)
    overall_result = models.CharField(max_length=50, default='Pass') # Pass, Fail, Conditional Approval
    remarks = models.TextField(blank=True, default='')
    rejection_reason = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"QC for {self.grn_number}: {self.overall_result}"


class StockBalance(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    item_id = models.CharField(max_length=64)
    item_code = models.CharField(max_length=64)
    item_name = models.CharField(max_length=200)
    category = models.CharField(max_length=100, default='Raw Material')
    uom = models.CharField(max_length=30, default='Kg')
    warehouse_id = models.CharField(max_length=64, default='wh-main')
    warehouse_name = models.CharField(max_length=200, default='Main Raw Material Warehouse')
    location = models.CharField(max_length=100, blank=True, default='')
    batch_lot = models.CharField(max_length=100, blank=True, default='HEAT-98421')
    quantity = models.FloatField(default=0)
    reserved_quantity = models.FloatField(default=0)
    available_quantity = models.FloatField(default=0)
    unit_rate = models.FloatField(default=0)
    total_value = models.FloatField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.item_code} in {self.warehouse_id}: {self.quantity} {self.uom}"


class StockReservation(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    reservation_number = models.CharField(max_length=64)
    project_id = models.CharField(max_length=64)
    job_number = models.CharField(max_length=64)
    item_id = models.CharField(max_length=64)
    item_code = models.CharField(max_length=64)
    item_name = models.CharField(max_length=200)
    reserved_quantity = models.FloatField(default=0)
    reserved_date = models.CharField(max_length=50)
    reserved_by = models.CharField(max_length=150)
    status = models.CharField(max_length=30, default='Reserved')

    def __str__(self):
        return f"Reserved {self.reserved_quantity} of {self.item_code} for {self.job_number}"


class MaterialIssue(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    issue_number = models.CharField(max_length=64, unique=True)
    project_id = models.CharField(max_length=64, blank=True, default='')
    job_id = models.CharField(max_length=64, blank=True, default='')
    job_number = models.CharField(max_length=64, blank=True, default='')
    work_order_id = models.CharField(max_length=64, blank=True, default='')
    work_order_number = models.CharField(max_length=64, blank=True, default='')
    bom_number = models.CharField(max_length=64, blank=True, default='')
    bom_revision = models.CharField(max_length=20, blank=True, default='Rev-01')
    production_stage = models.CharField(max_length=150, blank=True, default='')
    department = models.CharField(max_length=50, default='Production')
    issued_to = models.CharField(max_length=150)
    requested_by = models.CharField(max_length=150, blank=True, default='')
    issued_by = models.CharField(max_length=150, blank=True, default='')
    issue_date = models.CharField(max_length=50)
    warehouse_id = models.CharField(max_length=64, default='wh-main')
    warehouse_name = models.CharField(max_length=200, blank=True, default='Main Raw Material Warehouse')
    total_issue_value = models.FloatField(default=0)
    items = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=30, default='Fully Issued')
    notes = models.TextField(blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.issue_number} to {self.issued_to}"


class MaterialReturn(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    return_number = models.CharField(max_length=64, unique=True)
    project_id = models.CharField(max_length=64, blank=True, default='')
    job_number = models.CharField(max_length=64, blank=True, default='')
    work_order_number = models.CharField(max_length=64, blank=True, default='')
    material_issue_number = models.CharField(max_length=64, blank=True, default='')
    returned_by = models.CharField(max_length=150)
    received_by = models.CharField(max_length=150, blank=True, default='')
    department = models.CharField(max_length=50, default='Production')
    return_date = models.CharField(max_length=50)
    warehouse_id = models.CharField(max_length=64, default='wh-main')
    warehouse_name = models.CharField(max_length=200, blank=True, default='Main Raw Material Warehouse')
    total_return_value = models.FloatField(default=0)
    items = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=30, default='Completed')
    notes = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.return_number} from {self.returned_by}"


class StockLedgerEntry(models.Model):
    id = models.CharField(max_length=64, primary_key=True)
    date = models.CharField(max_length=50)
    transaction_type = models.CharField(max_length=50) # GRN, Material Issue, Material Return, Stock Adjustment
    reference_number = models.CharField(max_length=64)
    item_id = models.CharField(max_length=64)
    item_code = models.CharField(max_length=64)
    item_name = models.CharField(max_length=200)
    warehouse_id = models.CharField(max_length=64, default='wh-main')
    inward_quantity = models.FloatField(default=0)
    outward_quantity = models.FloatField(default=0)
    closing_quantity = models.FloatField(default=0)
    unit_rate = models.FloatField(default=0)
    total_amount = models.FloatField(default=0)
    performed_by = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Stock Ledger Entry'
        verbose_name_plural = 'Stock Ledger Entries'

    def __str__(self):
        return f"{self.date} [{self.transaction_type}] {self.item_code} bal: {self.closing_quantity}"


class ScrapEntry(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    scrap_number = models.CharField(max_length=64, unique=True)
    date = models.CharField(max_length=50)
    source = models.CharField(max_length=50, default='Production')
    source_reference = models.CharField(max_length=64, blank=True, default='')
    item_id = models.CharField(max_length=64, blank=True, default='')
    item_code = models.CharField(max_length=64)
    quantity = models.FloatField(default=0)
    uom = models.CharField(max_length=30, default='Kg')
    disposal_method = models.CharField(max_length=100, default='Recycling')
    estimated_value = models.FloatField(default=0)
    status = models.CharField(max_length=30, default='Identified')
    # what the Scrap & Rejection register shows (they were only kept in the browser before)
    item_name = models.CharField(max_length=255, blank=True, default='')
    job_id = models.CharField(max_length=64, blank=True, default='')
    reason = models.TextField(blank=True, default='')
    warehouse_id = models.CharField(max_length=64, blank=True, default='')
    warehouse_name = models.CharField(max_length=200, blank=True, default='')
    scrap_location = models.CharField(max_length=100, blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    created_by = models.CharField(max_length=150, blank=True, default='')

    class Meta:
        verbose_name = 'Scrap Entry'
        verbose_name_plural = 'Scrap Entries'

    def __str__(self):
        return f"{self.scrap_number} - {self.item_code} ({self.quantity} {self.uom})"


class StockTransfer(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    transfer_number = models.CharField(max_length=64, unique=True)
    transfer_date = models.CharField(max_length=50)
    from_warehouse_id = models.CharField(max_length=64, default='wh-main')
    from_warehouse_name = models.CharField(max_length=200, default='Main Raw Material Warehouse')
    from_location_code = models.CharField(max_length=100, blank=True, default='')
    to_warehouse_id = models.CharField(max_length=64, default='wh-scrap')
    to_warehouse_name = models.CharField(max_length=200, default='Scrap & Rejection Yard')
    to_location_code = models.CharField(max_length=100, blank=True, default='')
    reason = models.TextField(blank=True, default='')
    requested_by = models.CharField(max_length=150, default='')
    approved_by = models.CharField(max_length=150, default='')
    status = models.CharField(max_length=30, default='Completed')
    items = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.transfer_number}: {self.from_warehouse_name} -> {self.to_warehouse_name}"


class StockAdjustment(SoftDeleteModel):
    id = models.CharField(max_length=64, primary_key=True)
    adjustment_number = models.CharField(max_length=64, unique=True)
    adjustment_date = models.CharField(max_length=50)
    warehouse_id = models.CharField(max_length=64, default='wh-main')
    warehouse_name = models.CharField(max_length=200, default='Main Raw Material Warehouse')
    location_code = models.CharField(max_length=100, blank=True, default='')
    item_id = models.CharField(max_length=64, blank=True, default='')
    item_code = models.CharField(max_length=64)
    item_name = models.CharField(max_length=200)
    system_quantity = models.FloatField(default=0)
    physical_quantity = models.FloatField(default=0)
    difference_quantity = models.FloatField(default=0)
    unit_price = models.FloatField(default=0)
    adjustment_value = models.FloatField(default=0)
    reason = models.CharField(max_length=100, default='Damaged Stock')
    remarks = models.TextField(blank=True, default='')
    approved_by = models.CharField(max_length=150, default='')
    status = models.CharField(max_length=30, default='Approved')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.adjustment_number}: {self.item_code} diff {self.difference_quantity}"


class ItemPacking(models.Model):
    """An item bought in packets but used by weight / length: 1 packet = pack_size of the item's stock unit.
    `loose_quantity` is how much of the stock is in opened packets; the rest is sealed."""
    item_code = models.CharField(max_length=64, unique=True)
    pack_name = models.CharField(max_length=30, default='Packet')
    pack_size = models.FloatField()
    loose_quantity = models.FloatField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.item_code}: 1 {self.pack_name} = {self.pack_size:g}'
