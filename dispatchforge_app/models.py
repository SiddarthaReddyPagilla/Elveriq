"""Multi-tenant warehouse data model. All business records carry business_id."""
from datetime import datetime, timezone
from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Business(Base):
    __tablename__ = "businesses"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("business_id", "email"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="owner", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Warehouse(Base):
    __tablename__ = "warehouses"
    __table_args__ = (UniqueConstraint("business_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    city: Mapped[str] = mapped_column(String(120), default="", nullable=False)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("business_id", "sku"),
        CheckConstraint("reorder_point >= 0", name="product_reorder_nonnegative"),
        CheckConstraint("price_cents >= 0", name="product_price_nonnegative"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True, nullable=False)
    sku: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    unit: Mapped[str] = mapped_column(String(24), default="each", nullable=False)
    price_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reorder_point: Mapped[int] = mapped_column(Integer, default=5, nullable=False)


class StockLevel(Base):
    __tablename__ = "stock_levels"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "product_id"),
        CheckConstraint("on_hand >= 0", name="stock_on_hand_nonnegative"),
        CheckConstraint("reserved >= 0 AND reserved <= on_hand", name="stock_reserved_within_hand"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True, nullable=False)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    on_hand: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reserved: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True, nullable=False)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    on_hand_delta: Mapped[int] = mapped_column(Integer, default=0)
    reserved_delta: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(String(250), default="")
    transfer_id: Mapped[int | None] = mapped_column(ForeignKey("inventory_transfers.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (UniqueConstraint("business_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(String(254), default="")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (UniqueConstraint("business_id", "reference"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), nullable=False)
    reference: Mapped[str] = mapped_column(String(100), nullable=False)
    expected_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ordered")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (
        CheckConstraint("ordered_quantity > 0", name="purchase_order_quantity_positive"),
        CheckConstraint("received_quantity >= 0 AND received_quantity <= ordered_quantity",
                        name="purchase_order_received_within_ordered"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    ordered_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    received_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class CustomerOrder(Base):
    __tablename__ = "customer_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    customer_name: Mapped[str] = mapped_column(String(150), nullable=False)
    due_date: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="reserved", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OrderLine(Base):
    __tablename__ = "order_lines"
    __table_args__ = (CheckConstraint("quantity > 0", name="order_line_positive"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)


class InventoryTransfer(Base):
    """Warehouse-to-warehouse stock movement; one record per completed transfer."""
    __tablename__ = "inventory_transfers"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="transfer_quantity_positive"),
        UniqueConstraint("business_id", "idempotency_key", name="uq_inventory_transfers_tenant_key"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    source_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    destination_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    request_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class CycleCount(Base):
    """Physical stock count snapshot; posting adjusts the warehouse aggregate."""
    __tablename__ = "cycle_counts"
    __table_args__ = (
        CheckConstraint("expected_on_hand >= 0", name="count_expected_nonnegative"),
        CheckConstraint("counted_on_hand IS NULL OR counted_on_hand >= 0",
                        name="count_observed_nonnegative"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    expected_on_hand: Mapped[int] = mapped_column(Integer, nullable=False)
    counted_on_hand: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    note: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    posted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReturnReceipt(Base):
    """Idempotency reference and quantity audit for a restocked customer return."""
    __tablename__ = "return_receipts"
    __table_args__ = (
        UniqueConstraint("business_id", "reference"),
        CheckConstraint("quantity > 0", name="return_quantity_positive"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    customer_order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"), nullable=False)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    reference: Mapped[str] = mapped_column(String(100), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StaffInvitation(Base):
    """Expiring, single-use invitation; only a token hash is persisted."""
    __tablename__ = "staff_invitations"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WarehouseBin(Base):
    """Physical location inside one warehouse (not an inventory accounting record)."""
    __tablename__ = "warehouse_bins"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "code", name="uq_warehouse_bin_code"),
        CheckConstraint("capacity_units IS NULL OR capacity_units > 0", name="bin_capacity_positive"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    zone: Mapped[str] = mapped_column(String(60), default="", nullable=False)
    aisle: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    rack: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    shelf: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    capacity_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active: Mapped[bool] = mapped_column(default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BinStock(Base):
    """Warehouse stock placed in a specific bin; subset of StockLevel.on_hand."""
    __tablename__ = "bin_stocks"
    __table_args__ = (
        UniqueConstraint("bin_id", "product_id", name="uq_bin_product"),
        CheckConstraint("on_hand >= 0", name="bin_stock_on_hand_nonnegative"),
        CheckConstraint("allocated >= 0 AND allocated <= on_hand", name="bin_stock_allocated_within_hand"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    bin_id: Mapped[int] = mapped_column(ForeignKey("warehouse_bins.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    on_hand: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    allocated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class WarehouseTask(Base):
    """Guided putaway / relocation task with explicit work status."""
    __tablename__ = "warehouse_tasks"
    __table_args__ = (
        UniqueConstraint("business_id", "idempotency_key", name="uq_warehouse_task_key"),
        CheckConstraint("quantity > 0", name="warehouse_task_qty_positive"),
        CheckConstraint("priority BETWEEN 1 AND 5", name="warehouse_task_priority_range"),
        CheckConstraint("kind IN ('putaway', 'move', 'unlocate')", name="warehouse_task_kind_valid"),
        CheckConstraint("(kind = 'putaway' AND from_bin_id IS NULL AND to_bin_id IS NOT NULL) "
                        "OR (kind = 'move' AND from_bin_id IS NOT NULL AND to_bin_id IS NOT NULL "
                        "AND from_bin_id <> to_bin_id) "
                        "OR (kind = 'unlocate' AND from_bin_id IS NOT NULL AND to_bin_id IS NULL)",
                        name="warehouse_task_locations_valid"),
        CheckConstraint("status IN ('queued', 'assigned', 'in_progress', 'completed', 'canceled')",
                        name="warehouse_task_status_valid"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    from_bin_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse_bins.id"), nullable=True)
    to_bin_id: Mapped[int | None] = mapped_column(ForeignKey("warehouse_bins.id"), nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)
    note: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    assigned_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    completed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    scan_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WarehouseTaskEvent(Base):
    """Append-only accepted workflow transition history."""
    __tablename__ = "warehouse_task_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("warehouse_tasks.id"), nullable=False, index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BinCycleCount(Base):
    """Bin/SKU snapshot and two-person reviewable variance adjustment record."""
    __tablename__ = "bin_cycle_counts"
    __table_args__ = (
        CheckConstraint("expected_on_hand >= 0", name="bin_count_expected_nonnegative"),
        CheckConstraint("expected_allocated >= 0", name="bin_count_allocated_nonnegative"),
        CheckConstraint("expected_warehouse_on_hand >= 0", name="bin_count_warehouse_nonnegative"),
        CheckConstraint("counted_on_hand IS NULL OR counted_on_hand >= 0", name="bin_count_observed_nonnegative"),
        CheckConstraint("status IN ('open', 'posted', 'canceled')", name="bin_count_status_valid"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    bin_id: Mapped[int] = mapped_column(ForeignKey("warehouse_bins.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    expected_on_hand: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_allocated: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_warehouse_on_hand: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_movement_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_task_event_id: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    counted_on_hand: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    note: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    posted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OutboundPick(Base):
    """Order-specific bin reservation; picked units remain in the warehouse ledger until dispatch."""
    __tablename__ = "outbound_picks"
    __table_args__ = (
        UniqueConstraint("business_id", "idempotency_key", name="uq_outbound_pick_key"),
        CheckConstraint("quantity > 0", name="outbound_pick_qty_positive"),
        CheckConstraint("status IN ('queued', 'assigned', 'in_progress', 'picked', 'packed', 'shipped', 'canceled')", name="outbound_pick_status_valid"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"), nullable=False, index=True)
    order_line_id: Mapped[int] = mapped_column(ForeignKey("order_lines.id"), nullable=False)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), nullable=False)
    bin_id: Mapped[int] = mapped_column(ForeignKey("warehouse_bins.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)
    assigned_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    picked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    scan_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    picked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OutboundPickEvent(Base):
    """Durable worker events for outbound operations, including rejected scans."""
    __tablename__ = "outbound_pick_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    pick_id: Mapped[int] = mapped_column(ForeignKey("outbound_picks.id"), nullable=False, index=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboundCarton(Base):
    """Scannable carton for one outbound customer order."""
    __tablename__ = "outbound_cartons"
    __table_args__ = (UniqueConstraint("business_id", "code", name="uq_outbound_carton_code"),
        CheckConstraint("status IN ('open', 'sealed', 'shipped')", name="outbound_carton_status_valid"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(12), default="open", nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    sealed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OutboundCartonItem(Base):
    """One whole verified pick may be packed once, into exactly one carton."""
    __tablename__ = "outbound_carton_items"
    __table_args__ = (UniqueConstraint("pick_id", name="uq_carton_item_pick"),
        CheckConstraint("quantity > 0", name="outbound_carton_item_qty_positive"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    carton_id: Mapped[int] = mapped_column(ForeignKey("outbound_cartons.id"), nullable=False, index=True)
    pick_id: Mapped[int] = mapped_column(ForeignKey("outbound_picks.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    packed_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboundShipment(Base):
    """Exactly one final goods issue per customer order; not a purchased carrier label."""
    __tablename__ = "outbound_shipments"
    __table_args__ = (UniqueConstraint("order_id", name="uq_shipment_order"),
        UniqueConstraint("business_id", "idempotency_key", name="uq_shipment_key"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("customer_orders.id"), nullable=False)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    carrier: Mapped[str] = mapped_column(String(80), nullable=False)
    tracking_reference: Mapped[str] = mapped_column(String(120), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    shipped_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    shipped_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class InboundNotice(Base):
    """Supplier advance shipment notice bound to an existing purchase order."""
    __tablename__ = "inbound_notices"
    __table_args__ = (UniqueConstraint("business_id", "reference", name="uq_inbound_reference"),
        CheckConstraint("status IN ('planned', 'arrived', 'closed', 'canceled')", name="inbound_notice_status_valid"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    reference: Mapped[str] = mapped_column(String(100), nullable=False)
    supplier_reference: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    dock: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="planned", nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    arrived_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class InboundNoticeLine(Base):
    """Expected, accepted and damaged units; damage never increases on-hand."""
    __tablename__ = "inbound_notice_lines"
    __table_args__ = (UniqueConstraint("notice_id", "purchase_line_id", name="uq_inbound_notice_po_line"),
        CheckConstraint("expected > 0", name="inbound_expected_positive"),
        CheckConstraint("accepted >= 0 AND damaged >= 0 AND accepted + damaged <= expected",
            name="inbound_disposition_within_expected"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    notice_id: Mapped[int] = mapped_column(ForeignKey("inbound_notices.id"), nullable=False, index=True)
    purchase_line_id: Mapped[int] = mapped_column(ForeignKey("purchase_order_lines.id"), nullable=False)
    expected: Mapped[int] = mapped_column(Integer, nullable=False)
    accepted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    damaged: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

class InboundReceipt(Base):
    """Durable disposition with globally unique tenant retry key."""
    __tablename__ = "inbound_receipts"
    __table_args__ = (UniqueConstraint("business_id", "idempotency_key", name="uq_inbound_receipt_key"),
        CheckConstraint("accepted >= 0 AND damaged >= 0 AND accepted + damaged > 0", name="inbound_receipt_positive"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    notice_id: Mapped[int] = mapped_column(ForeignKey("inbound_notices.id"), nullable=False, index=True)
    notice_line_id: Mapped[int] = mapped_column(ForeignKey("inbound_notice_lines.id"), nullable=False)
    accepted: Mapped[int] = mapped_column(Integer, nullable=False)
    damaged: Mapped[int] = mapped_column(Integer, nullable=False)
    scan_sku: Mapped[str] = mapped_column(String(80), nullable=False)
    damage_note: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class InboundNoticeEvent(Base):
    """Immutable inbound arrival/closure operations trail."""
    __tablename__ = "inbound_notice_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    notice_id: Mapped[int] = mapped_column(ForeignKey("inbound_notices.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class WarehouseException(Base):
    """Operator-owned operational incident with verified tenant-bound source."""
    __tablename__ = "warehouse_exceptions"
    __table_args__ = (UniqueConstraint("business_id", "dedupe_key", name="uq_warehouse_exception_key"),
        CheckConstraint("status IN ('open','acknowledged','resolved')", name="warehouse_exception_status_valid"),
        CheckConstraint("severity IN ('low','medium','high','critical')", name="warehouse_exception_severity_valid"),
        CheckConstraint("category IN ('manual','inbound_damage','inbound_shortage','outbound_short_pick','shipment_issue','stock_discrepancy')", name="warehouse_exception_category_valid"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[int | None] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    severity: Mapped[str] = mapped_column(String(12), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    detail: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default='open', nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    assigned_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

class WarehouseExceptionEvent(Base):
    """Append-only case assignment, acknowledgment and resolution evidence."""
    __tablename__ = "warehouse_exception_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    exception_id: Mapped[int] = mapped_column(ForeignKey("warehouse_exceptions.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

class ShipmentTrackingUpdate(Base):
    """Manually recorded shipment milestones, NOT carrier-verified tracking."""
    __tablename__ = "shipment_tracking_updates"
    __table_args__ = (UniqueConstraint("business_id", "idempotency_key", name="uq_tracking_retry_key"),
        CheckConstraint("milestone IN ('in_transit','out_for_delivery','delayed','exception','delivered')", name="tracking_milestone_valid"))
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), nullable=False, index=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("outbound_shipments.id"), nullable=False, index=True)
    milestone: Mapped[str] = mapped_column(String(24), nullable=False)
    location: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    note: Mapped[str] = mapped_column(String(250), default="", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InventoryLot(Base):
    """Product lot identity and status; not an independent stock ledger."""
    __tablename__ = 'inventory_lots'
    __table_args__ = (
        UniqueConstraint('business_id', 'product_id', 'lot_code', name='uq_inventory_lot_identity'),
        CheckConstraint("status IN ('active','recalled')", name='lot_status_valid'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey('businesses.id'), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey('products.id'), nullable=False)
    lot_code: Mapped[str] = mapped_column(String(80), nullable=False)
    manufacturer: Mapped[str] = mapped_column(String(120), default='', nullable=False)
    manufactured_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default='active', nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LotBinObservation(Base):
    """Latest evidenced physical lot quantity in a bin, not accounting stock."""
    __tablename__ = 'lot_bin_observations'
    __table_args__ = (
        UniqueConstraint('business_id','lot_id','bin_id',name='uq_lot_bin_observation'),
        CheckConstraint('quantity >= 0', name='lot_bin_quantity_nonnegative'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey('businesses.id'), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey('warehouses.id'), nullable=False)
    bin_id: Mapped[int] = mapped_column(ForeignKey('warehouse_bins.id'), nullable=False)
    lot_id: Mapped[int] = mapped_column(ForeignKey('inventory_lots.id'), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    observed_by: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InventoryLotEvent(Base):
    """Append-only trace for lot registration, observations, and recalls."""
    __tablename__ = 'inventory_lot_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey('businesses.id'), nullable=False, index=True)
    lot_id: Mapped[int] = mapped_column(ForeignKey('inventory_lots.id'), nullable=False)
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str] = mapped_column(String(250), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class QualityHold(Base):
    """Quarantine of physical bin/SKU units pending QA disposition.

    A hold never posts stock: it removes units from availability until an
    authorized, reasoned release. Holds are bin-level, not lot-level.
    """
    __tablename__ = 'quality_holds'
    __table_args__ = (
        UniqueConstraint('business_id', 'idempotency_key', name='uq_quality_hold_key'),
        CheckConstraint('quantity > 0', name='quality_hold_qty_positive'),
        CheckConstraint("status IN ('active','released')", name='quality_hold_status_valid'),
        CheckConstraint("(status = 'active' AND released_at IS NULL AND released_by IS NULL) OR "
                        "(status = 'released' AND released_at IS NOT NULL AND released_by IS NOT NULL)",
                        name='quality_hold_release_consistent'),
        Index('ix_quality_holds_bin_sku', 'business_id', 'bin_id', 'product_id', 'status'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey('businesses.id'), nullable=False, index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey('warehouses.id'), nullable=False)
    bin_id: Mapped[int] = mapped_column(ForeignKey('warehouse_bins.id'), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey('products.id'), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(250), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default='active', nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    released_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_reason: Mapped[str] = mapped_column(String(250), default='', nullable=False)


class QualityHoldEvent(Base):
    __tablename__ = 'quality_hold_events'
    __table_args__ = (
        UniqueConstraint('hold_id', 'kind', name='uq_quality_event_kind'),
        CheckConstraint("kind IN ('placed','released','disposed')", name='quality_event_kind'),
        Index('ix_quality_event_timeline', 'business_id', 'hold_id', 'id'),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey('businesses.id'))
    hold_id: Mapped[int] = mapped_column(ForeignKey('quality_holds.id'))
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    kind: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(250))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    retry_key: Mapped[str | None] = mapped_column(String(128))
