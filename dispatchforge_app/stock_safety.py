"""Shared inventory availability: one definition of what stock may be used.

Authoritative quantities come from the stock ledger (StockLevel / BinStock).
Restrictions are applied per physical bin/SKU and never double-counted:

* lot-restricted bin/SKU (observed recalled or expired lot) -> ALL bin units blocked;
* otherwise active quality-hold units are blocked (capped at bin on-hand).

    blocked(bin)            = on_hand            if lot-restricted
                            = min(held, on_hand) otherwise
    free(bin)               = on_hand - allocated - blocked      (new bin work)
    confirmable(bin)        = on_hand - blocked                  (finishing planned work)
    available_to_promise(wh)= on_hand - reserved - sum(blocked)  (new reservations/transfers)

Observed lot quantities are advisory evidence only; they decide WHETHER a bin is
restricted but never replace ledger quantities.
"""
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from .errors import DomainError
from .lot_service import restricted_bin_expr
from .models import (BinStock, InventoryLot, LotBinObservation, Product, StockLevel,
                     Warehouse, WarehouseBin, utcnow)
from .quality_service import held_units_expr


def _bin_parts(as_of=None):
    """(lot_restricted_units, quality_held_units) for the correlated BinStock row."""
    restricted = restricted_bin_expr(as_of)
    held = held_units_expr()
    capped_held = case((held > BinStock.on_hand, BinStock.on_hand), else_=held)
    return (case((restricted, BinStock.on_hand), else_=0),
            case((restricted, 0), else_=capped_held))


def bin_restriction_parts(as_of=None):
    """Public (lot_restricted_units, quality_held_units) per correlated bin row."""
    return _bin_parts(as_of)


def bin_blocked_units_expr(as_of=None):
    restricted_units, held_units = _bin_parts(as_of)
    return restricted_units + held_units


def bin_free_units_expr(as_of=None):
    """Units new move/unlocate/pick work may reserve from the correlated bin."""
    return BinStock.on_hand - BinStock.allocated - bin_blocked_units_expr(as_of)


def bin_confirmable_units_expr(as_of=None):
    """Units planned work may still physically remove when it is confirmed."""
    return BinStock.on_hand - bin_blocked_units_expr(as_of)


def lock_stock_row(session: Session, stock_id: int) -> None:
    """Take the warehouse/SKU row lock BEFORE a restriction-aware UPDATE.

    Under PostgreSQL READ COMMITTED a conditional UPDATE that blocks on a row
    lock re-checks only the row itself; its correlated subqueries (holds, lot
    observations) still use the statement's original snapshot. Locking first in
    a separate statement makes the following UPDATE see any hold or recall that
    committed while we waited. Holds, tasks, picks and transfers take this lock.
    """
    session.execute(select(StockLevel.id).where(StockLevel.id == stock_id).with_for_update())


def _warehouse_sum(expr):
    return (select(func.coalesce(func.sum(expr), 0))
            .where(BinStock.business_id == StockLevel.business_id,
                   BinStock.warehouse_id == StockLevel.warehouse_id,
                   BinStock.product_id == StockLevel.product_id)
            .correlate(StockLevel).scalar_subquery())


def warehouse_blocked_units_expr(as_of=None):
    """Blocked bin units for the correlated StockLevel row."""
    return _warehouse_sum(bin_blocked_units_expr(as_of))


def available_to_promise_expr(as_of=None):
    """Use inside the conditional UPDATE that reserves or removes StockLevel units."""
    return StockLevel.on_hand - StockLevel.reserved - warehouse_blocked_units_expr(as_of)


def availability(session: Session, bid: int, wid: int | None = None,
                 sku: str | None = None, limit=None, offset=0) -> list[dict]:
    """Per warehouse/SKU availability, separating ledger values from lot evidence."""
    if wid is not None and session.scalar(select(Warehouse.id).where(
            Warehouse.id == wid, Warehouse.business_id == bid)) is None:
        raise DomainError('Warehouse not found', 404)
    as_of = utcnow()
    restricted_units, held_units = _bin_parts(as_of)
    observed = (select(func.coalesce(func.sum(LotBinObservation.quantity), 0))
                .join(InventoryLot, InventoryLot.id == LotBinObservation.lot_id)
                .where(LotBinObservation.business_id == StockLevel.business_id,
                       LotBinObservation.warehouse_id == StockLevel.warehouse_id,
                       InventoryLot.business_id == StockLevel.business_id,
                       InventoryLot.product_id == StockLevel.product_id,
                       LotBinObservation.quantity > 0,
                       or_(InventoryLot.status == 'recalled',
                           and_(InventoryLot.expires_on.is_not(None),
                                InventoryLot.expires_on <= as_of)))
                .correlate(StockLevel).scalar_subquery())
    active = select(WarehouseBin.id).where(WarehouseBin.business_id == BinStock.business_id,
        WarehouseBin.warehouse_id == BinStock.warehouse_id, WarehouseBin.id == BinStock.bin_id,
        WarehouseBin.active.is_(True)).correlate(BinStock).exists()
    free = bin_free_units_expr(as_of)
    pickable = case((and_(active, free > 0), free), else_=0)
    q = (select(StockLevel, Product.sku, Warehouse.name,
                _warehouse_sum(BinStock.on_hand).label('placed'),
                _warehouse_sum(restricted_units).label('lot_restricted'),
                _warehouse_sum(held_units).label('quality_held'),
                _warehouse_sum(pickable), _warehouse_sum(BinStock.allocated),
                _warehouse_sum(held_units_expr()), observed.label('observed'))
         .join(Product, Product.id == StockLevel.product_id)
         .join(Warehouse, Warehouse.id == StockLevel.warehouse_id)
         .where(StockLevel.business_id == bid, Product.business_id == bid,
                Warehouse.business_id == bid))
    if wid is not None:
        q = q.where(StockLevel.warehouse_id == wid)
    if sku:
        q = q.where(Product.sku == sku.strip().upper())
    rows = []
    for stock, product_sku, name, placed, restricted, held, safe, allocated, raw, observed_units in session.execute(
            q.order_by(Warehouse.name, Product.sku, StockLevel.id).offset(offset).limit(limit)):
        placed, restricted, held = int(placed or 0), int(restricted or 0), int(held or 0)
        blocked = restricted + held
        rows.append({
            'warehouse_id': stock.warehouse_id, 'warehouse': name, 'sku': product_sku,
            'on_hand': stock.on_hand, 'reserved': stock.reserved,
            'placed': placed, 'unlocated': stock.on_hand - placed,
            'safe_to_pick': int(safe), 'allocated': int(allocated),
            'active_hold_units': int(raw), 'quality_held': held, 'lot_restricted': restricted, 'blocked': blocked,
            'available_to_promise': max(0, stock.on_hand - stock.reserved - blocked),
            'observed_restricted_lot_units': int(observed_units or 0),
            'observed_lot_units_are_advisory': True,
        })
    return rows
