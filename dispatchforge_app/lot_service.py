
"""Advisory lot identity and traceability; stock ledger remains authoritative.

Lot observations are non-posting snapshots and are NOT guaranteed genealogy.
Do not claim FEFO enforced or use observations alone to ship regulated goods.
"""
from datetime import datetime, date, timezone, timedelta
import re
from sqlalchemy import select, func, update, exists, and_, or_
from sqlalchemy.orm import Session
from .errors import DomainError
from .models import (Product, Warehouse, WarehouseBin, BinStock, InventoryLot,
                     StockLevel, LotBinObservation, InventoryLotEvent, utcnow)

CODE = re.compile(r'[A-Z0-9][A-Z0-9._:-]{0,79}\Z')

def normalize_code(value):
    code = (value or '').strip().upper()
    if not CODE.fullmatch(code):
        raise DomainError('Lot code must be 1-80 letters, numbers or ._:-')
    return code


def validate_dates(manufactured_on, expires_on):
    for value in (manufactured_on, expires_on):
        if value is not None and (not isinstance(value, datetime) or value.tzinfo is None):
            raise DomainError('Lot dates must be timezone-aware')
    if manufactured_on and expires_on and manufactured_on >= expires_on:
        raise DomainError('Expiry must occur after manufacture date')
    return manufactured_on, expires_on


def tenant_product(session, bid, sku):
    product = session.scalar(select(Product).where(Product.business_id == bid,
                        Product.sku == (sku or '').strip().upper()))
    if not product:
        raise DomainError('SKU not found in workspace', 404)
    return product


def tenant_lot(session, bid, lot_id, lock=False):
    q = select(InventoryLot).where(InventoryLot.id == lot_id, InventoryLot.business_id == bid)
    lot = session.scalar(q.with_for_update() if lock else q)
    if lot is None:
        raise DomainError('Lot not found in workspace', 404)
    return lot


def add_event(session, bid, lot_id, actor_id, action, detail):
    session.add(InventoryLotEvent(business_id=bid, lot_id=lot_id, actor_id=actor_id,
                                 action=action, detail=detail[:250]))


def create_lot(session, bid, sku, code, manufacturer, manufactured_on,
               expires_on, actor_id):
    product = tenant_product(session, bid, sku)
    code = normalize_code(code)
    validate_dates(manufactured_on, expires_on)
    manufacturer = (manufacturer or '').strip()
    if len(manufacturer) > 120:
        raise DomainError('Manufacturer name is too long')
    found = session.scalar(select(InventoryLot).where(InventoryLot.business_id == bid,
        InventoryLot.product_id == product.id, InventoryLot.lot_code == code))
    if found:
        if (found.manufacturer, found.manufactured_on, found.expires_on) != (manufacturer, manufactured_on, expires_on):
            raise DomainError('Existing lot has conflicting batch metadata', 409)
        return found, True
    lot = InventoryLot(business_id=bid, product_id=product.id, lot_code=code,
        manufacturer=manufacturer, manufactured_on=manufactured_on, expires_on=expires_on,
        created_by=actor_id, status='active')
    session.add(lot)
    session.flush()
    add_event(session,bid,lot.id,actor_id,'registered',f'Lot {code} registered')
    return lot, False


def lot_detail(session, bid, lot_id):
    lot = tenant_lot(session, bid, lot_id)
    product = session.scalar(select(Product).where(Product.id == lot.product_id,
        Product.business_id == bid))
    return dict(id=lot.id, sku=product.sku, code=lot.lot_code, status=lot.status,
        exposure=expiry_bucket(lot), manufacturer=lot.manufacturer,
        manufactured_on=lot.manufactured_on.isoformat() if lot.manufactured_on else None,
        expires_on=lot.expires_on.isoformat() if lot.expires_on else None,
        created_at=lot.created_at.isoformat())


def list_lots(session, bid, sku=None, status=None, limit=100, after_id=None):
    if status not in (None, 'active','recalled'):
        raise DomainError('Invalid lot status')
    q = select(InventoryLot).where(InventoryLot.business_id == bid)
    if sku:
        q = q.where(InventoryLot.product_id == tenant_product(session,bid,sku).id)
    if status:
        q = q.where(InventoryLot.status == status)
    if after_id is not None:
        q = q.where(InventoryLot.id < after_id)
    result = session.scalars(q.order_by(InventoryLot.id.desc()).limit(min(200,max(1,limit)))).all()
    products = dict(session.execute(select(Product.id,Product.sku).where(Product.business_id == bid)).all())
    return [dict(id=l.id,sku=products[l.product_id],code=l.lot_code,
        status=l.status,exposure=expiry_bucket(l),
        expires_on=l.expires_on.isoformat() if l.expires_on else None)
        for l in result]


def tenant_bin_stock(session, bid, warehouse_id, bin_id, product_id):
    bin_row=session.scalar(select(WarehouseBin).where(WarehouseBin.id==bin_id,
        WarehouseBin.business_id==bid,WarehouseBin.warehouse_id==warehouse_id,
        WarehouseBin.active.is_(True)))
    stock=session.scalar(select(BinStock).where(BinStock.bin_id==bin_id,
        BinStock.business_id==bid,BinStock.warehouse_id==warehouse_id,
        BinStock.product_id==product_id).with_for_update())
    if not bin_row or not stock:
        raise DomainError('Active bin with SKU stock not found',404)
    return stock


def observe_lot(session, bid, lot_id, warehouse_id, bin_id, quantity, actor_id):
    if type(quantity) is not int or not 0 <= quantity <= 1_000_000:
        raise DomainError('Observed quantity must be 0 to 1,000,000')
    lot = tenant_lot(session,bid,lot_id,lock=True)
    if lot.status != 'active':
        raise DomainError('Cannot observe recalled lot as available',409)
    session.scalar(select(StockLevel.id).where(StockLevel.business_id == bid,
        StockLevel.warehouse_id == warehouse_id, StockLevel.product_id == lot.product_id
    ).with_for_update())
    stock = tenant_bin_stock(session,bid,warehouse_id,bin_id,lot.product_id)
    previous=session.scalar(select(LotBinObservation).where(
        LotBinObservation.business_id==bid,LotBinObservation.bin_id==bin_id,
        LotBinObservation.lot_id==lot_id).with_for_update())
    total=int(session.scalar(select(func.coalesce(func.sum(LotBinObservation.quantity),0))
        .join(InventoryLot,InventoryLot.id==LotBinObservation.lot_id)
        .where(LotBinObservation.business_id==bid,LotBinObservation.bin_id==bin_id,
               InventoryLot.product_id==lot.product_id)) or 0)
    if total - (previous.quantity if previous else 0) + quantity > stock.on_hand:
        raise DomainError('Observed lot units exceed physical bin stock',409)
    if previous is not None and previous.quantity == quantity:
        return previous, True
    if previous is None:
        previous=LotBinObservation(business_id=bid,warehouse_id=warehouse_id,
            bin_id=bin_id,lot_id=lot_id,quantity=quantity,observed_by=actor_id)
        session.add(previous)
    else:
        previous.quantity=quantity
        previous.observed_by=actor_id
        previous.observed_at=utcnow()
    session.flush()
    add_event(session,bid,lot_id,actor_id,'observed',
        f'Warehouse {warehouse_id}, bin {bin_id}: {quantity} observed units')
    return previous, False


def lot_observations(session,bid,lot_id):
    tenant_lot(session,bid,lot_id)
    q=select(LotBinObservation,WarehouseBin.code).join(WarehouseBin,WarehouseBin.id==LotBinObservation.bin_id).where(
        LotBinObservation.business_id==bid,LotBinObservation.lot_id==lot_id,
        WarehouseBin.business_id==bid)
    return [dict(warehouse_id=o.warehouse_id,bin_id=o.bin_id,bin_code=code,
        quantity=o.quantity,observed_at=o.observed_at.isoformat()) for o,code in session.execute(q)]


def lot_events(session,bid,lot_id,limit=100):
    tenant_lot(session,bid,lot_id)
    q=select(InventoryLotEvent).where(InventoryLotEvent.business_id==bid,
        InventoryLotEvent.lot_id==lot_id).order_by(InventoryLotEvent.id.desc()).limit(min(200,max(1,limit)))
    return [dict(id=e.id,action=e.action,detail=e.detail,
        actor_id=e.actor_id,at=e.created_at.isoformat()) for e in session.scalars(q)]


def _lock_observed_stock(session, bid, lot):
    # Match transfer_stock lock order even when warehouse and stock IDs diverge.
    warehouses = select(LotBinObservation.warehouse_id).where(
        LotBinObservation.business_id == bid, LotBinObservation.lot_id == lot.id,
        LotBinObservation.quantity > 0)
    session.scalars(select(StockLevel.id).where(StockLevel.business_id == bid,
        StockLevel.product_id == lot.product_id, StockLevel.warehouse_id.in_(warehouses)
    ).order_by(StockLevel.id).with_for_update()).all()


def recall_lot(session,bid,lot_id,actor_id,reason):
    reason=(reason or '').strip()
    if not 8 <= len(reason) <= 250:
        raise DomainError('Recall justification must contain 8-250 characters')
    lot=tenant_lot(session,bid,lot_id,lock=True)
    if lot.status=='recalled':
        raise DomainError('Lot is already recalled',409)
    _lock_observed_stock(session, bid, lot)
    lot.status='recalled'
    add_event(session,bid,lot_id,actor_id,'recalled',reason)
    session.flush()
    return lot


def restore_lot(session,bid,lot_id,actor_id,reason):
    reason=(reason or '').strip()
    if not 8 <= len(reason) <= 250:
        raise DomainError('Release justification must contain 8-250 characters')
    lot=tenant_lot(session,bid,lot_id,lock=True)
    if lot.status!='recalled':
        raise DomainError('Only recalled lots can be restored',409)
    _lock_observed_stock(session, bid, lot)
    lot.status='active'
    add_event(session,bid,lot_id,actor_id,'restored',reason)
    session.flush()
    return lot


def expiry_bucket(lot,now=None,warning_days=30):
    now=now or utcnow()
    if lot.status=='recalled':return 'recalled'
    if lot.expires_on is None:return 'unknown'
    expiry=lot.expires_on
    if expiry.tzinfo is None:expiry=expiry.replace(tzinfo=timezone.utc)
    if expiry <= now:return 'expired'
    if expiry <= now+timedelta(days=warning_days):return 'expiring_soon'
    return 'current'


def expiry_metrics(session,bid,warehouse_id=None,warning_days=30):
    if not 1 <= warning_days <= 365:
        raise DomainError('Warning horizon must be 1-365 days')
    if warehouse_id is not None and session.scalar(select(Warehouse.id).where(
        Warehouse.id==warehouse_id,Warehouse.business_id==bid)) is None:
        raise DomainError('Warehouse not found',404)
    q=select(InventoryLot).where(InventoryLot.business_id==bid)
    if warehouse_id is not None:
        q=q.where(InventoryLot.id.in_(select(LotBinObservation.lot_id).where(
            LotBinObservation.business_id==bid,LotBinObservation.warehouse_id==warehouse_id,
            LotBinObservation.quantity>0)))
    summary={'current':0,'expiring_soon':0,'expired':0,'recalled':0,'unknown':0}
    for lot in session.scalars(q):summary[expiry_bucket(lot,warning_days=warning_days)]+=1
    return dict(summary,warehouse_id=warehouse_id,warning_days=warning_days,
                advisory_only=True)


def recalled_bin_expr():
    """Conservative new-pick guard: any observed recalled lot locks the whole bin/SKU."""
    return exists(select(LotBinObservation.id).join(InventoryLot,
        InventoryLot.id==LotBinObservation.lot_id).where(
        LotBinObservation.business_id==BinStock.business_id,
        LotBinObservation.warehouse_id==BinStock.warehouse_id,
        LotBinObservation.bin_id==BinStock.bin_id,
        InventoryLot.business_id==BinStock.business_id,
        InventoryLot.product_id==BinStock.product_id,
        InventoryLot.status=='recalled',LotBinObservation.quantity>0)
        .correlate(BinStock))


def restricted_bin_expr(as_of=None):
    """Observed recalled OR expired units block the entire bin/SKU for new picks.

    Conservative by-bin guard: this is NOT batch-specific stock allocation.
    An absent observation cannot prove that a bin contains no restricted lots.
    """
    cutoff = as_of or utcnow()
    if cutoff.tzinfo is None:
        raise DomainError('Restriction cutoff must have a timezone')
    return exists(select(LotBinObservation.id).join(InventoryLot,
        InventoryLot.id == LotBinObservation.lot_id).where(
        LotBinObservation.business_id == BinStock.business_id,
        LotBinObservation.warehouse_id == BinStock.warehouse_id,
        LotBinObservation.bin_id == BinStock.bin_id,
        InventoryLot.business_id == BinStock.business_id,
        InventoryLot.product_id == BinStock.product_id,
        LotBinObservation.quantity > 0,
        or_(InventoryLot.status == 'recalled',
            and_(InventoryLot.expires_on.is_not(None),
                 InventoryLot.expires_on <= cutoff)))
        .correlate(BinStock))


def restricted_locations(session, bid, warehouse_id=None, limit=100):
    """Read-only evidence of restricted bin/SKU pairs; observations may be stale."""
    if warehouse_id is not None and not session.scalar(select(Warehouse.id).where(
            Warehouse.id == warehouse_id, Warehouse.business_id == bid)):
        raise DomainError('Warehouse not found', 404)
    if type(limit) is not int or not 1 <= limit <= 200:
        raise DomainError('Limit must be between 1 and 200')
    cutoff = utcnow()
    q = (select(LotBinObservation, InventoryLot, Product.sku, WarehouseBin.code)
         .join(InventoryLot, InventoryLot.id == LotBinObservation.lot_id)
         .join(Product, Product.id == InventoryLot.product_id)
         .join(WarehouseBin, WarehouseBin.id == LotBinObservation.bin_id)
         .where(LotBinObservation.business_id == bid,
                InventoryLot.business_id == bid, Product.business_id == bid,
                WarehouseBin.business_id == bid,
                WarehouseBin.warehouse_id == LotBinObservation.warehouse_id,
                LotBinObservation.quantity > 0,
                or_(InventoryLot.status == 'recalled',
                    and_(InventoryLot.expires_on.is_not(None),
                         InventoryLot.expires_on <= cutoff))))
    if warehouse_id is not None:
        q = q.where(LotBinObservation.warehouse_id == warehouse_id)
    result = []
    for obs, lot, sku, code in session.execute(q.order_by(LotBinObservation.id.desc()).limit(limit)):
        result.append(dict(warehouse_id=obs.warehouse_id, bin_id=obs.bin_id,
            bin_code=code, sku=sku, lot_id=lot.id, lot_code=lot.lot_code,
            reason='recalled' if lot.status == 'recalled' else 'expired',
            observed_units=obs.quantity, observed_at=obs.observed_at.isoformat(),
            expires_on=lot.expires_on.isoformat() if lot.expires_on else None))
    return result


def restriction_summary(session, bid, warehouse_id=None):
    """Counts restricted observed locations, not authoritative held stock units."""
    if warehouse_id is not None and not session.scalar(select(Warehouse.id).where(
            Warehouse.id == warehouse_id, Warehouse.business_id == bid)):
        raise DomainError('Warehouse not found', 404)
    cutoff = utcnow()
    q = (select(LotBinObservation.bin_id, InventoryLot.product_id, InventoryLot.status,
                InventoryLot.expires_on, LotBinObservation.quantity)
         .join(InventoryLot, InventoryLot.id == LotBinObservation.lot_id)
         .where(LotBinObservation.business_id == bid, InventoryLot.business_id == bid,
                LotBinObservation.quantity > 0,
                or_(InventoryLot.status == 'recalled',
                    and_(InventoryLot.expires_on.is_not(None), InventoryLot.expires_on <= cutoff))))
    if warehouse_id is not None:
        q=q.where(LotBinObservation.warehouse_id == warehouse_id)
    pairs=set(); recalled=expired=observed_units=0
    for bin_id,product_id,status,expires_on,quantity in session.execute(q):
        pairs.add((bin_id,product_id))
        observed_units+=quantity
        if status=='recalled':recalled+=1
        else:expired+=1
    return dict(warehouse_id=warehouse_id,restricted_bin_skus=len(pairs),
                recalled_observations=recalled,expired_observations=expired,
                restricted_observed_units=observed_units,
                advisory_only=True,stock_ledger_unchanged=True)
