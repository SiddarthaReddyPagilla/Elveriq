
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
                     LotBinObservation, InventoryLotEvent, utcnow)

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
