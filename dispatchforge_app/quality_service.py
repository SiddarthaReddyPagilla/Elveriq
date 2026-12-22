"""Quality holds (quarantine) for physical bin/SKU stock.

A hold removes units from availability without posting stock. Holds are
bin-level: they quarantine a quantity of a SKU in one bin, not a specific lot.

Concurrency: placement and release lock the warehouse/SKU StockLevel row, the
same serialization lock used by warehouse tasks, picks and bin counts, so a
hold cannot interleave with a movement that consumes the same units.
"""
import hashlib
import json
import re

from datetime import timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from .posting import posting
from .errors import DomainError
from .inventory_service import clean_text, get_stock
from .models import (BinStock, Product, QualityHold, StockLevel, StockMovement,
                     QualityHoldEvent, User, WarehouseBin, utcnow)

KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,127}\Z")


def held_units_expr():
    """Active held units for the correlated BinStock row (tenant-scoped SQL).

    Use inside the same conditional UPDATE that consumes bin stock.
    """
    return (select(func.coalesce(func.sum(QualityHold.quantity), 0))
            .where(QualityHold.business_id == BinStock.business_id,
                   QualityHold.bin_id == BinStock.bin_id,
                   QualityHold.product_id == BinStock.product_id,
                   QualityHold.status == 'active')
            .correlate(BinStock).scalar_subquery())


def held_units(session: Session, bid: int, bin_id: int, product_id: int) -> int:
    return int(session.scalar(select(func.coalesce(func.sum(QualityHold.quantity), 0)).where(
        QualityHold.business_id == bid, QualityHold.bin_id == bin_id,
        QualityHold.product_id == product_id, QualityHold.status == 'active')) or 0)


def _authorize(session, bid, actor_id, *, disposal=False):
    role = session.scalar(select(User.role).where(User.business_id == bid, User.id == actor_id))
    if role != 'owner' and (disposal or role != 'manager'):
        raise DomainError('Insufficient quality permissions', 403)


def _reason(value: str, label: str) -> str:
    value = (value or '').strip()
    if not 8 <= len(value) <= 250:
        raise DomainError(f'{label} must contain 8-250 characters')
    return value


def _lock_stock(session: Session, bid: int, wid: int, pid: int) -> StockLevel:
    stock = session.scalar(select(StockLevel).where(
        StockLevel.business_id == bid, StockLevel.warehouse_id == wid,
        StockLevel.product_id == pid).with_for_update().execution_options(populate_existing=True))
    if stock is None:
        raise DomainError('Warehouse stock record not found', 404)
    return stock


def _fingerprint(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _replay(session: Session, bid: int, key: str, fingerprint: str):
    previous = session.scalar(select(QualityHold).where(
        QualityHold.business_id == bid, QualityHold.idempotency_key == key))
    if previous is not None and previous.request_fingerprint != fingerprint:
        raise DomainError('Idempotency key already used for a different quality hold', 409)
    return previous


def _record(session, hold, actor_id, kind, reason, retry_key=None):
    session.add(QualityHoldEvent(business_id=hold.business_id, hold_id=hold.id,
        actor_id=actor_id, kind=kind, reason=reason, retry_key=retry_key))
    session.flush()


@posting
def place_hold(session: Session, bid: int, wid: int, bin_id: int, sku: str,
               quantity: int, reason: str, actor_id: int,
               idempotency_key: str | None) -> tuple[QualityHold, bool]:
    """Quarantine units in a bin. Returns (hold, replayed)."""
    _authorize(session, bid, actor_id)
    if type(quantity) is not int or not 1 <= quantity <= 1_000_000:
        raise DomainError('Hold quantity must be between 1 and 1,000,000')
    if not isinstance(idempotency_key, str) or not KEY.fullmatch(idempotency_key):
        raise DomainError('Idempotency-Key required (8-128 safe characters)')
    reason = _reason(reason, 'Hold reason')
    sku = clean_text(sku, 'SKU', 80).upper()
    fingerprint = _fingerprint({'warehouse_id': wid, 'bin_id': bin_id, 'sku': sku,
                                'quantity': quantity, 'reason': reason})
    previous = _replay(session, bid, idempotency_key, fingerprint)
    if previous is not None:
        return previous, True
    product, _ = get_stock(session, bid, wid, sku)
    _lock_stock(session, bid, wid, product.id)
    # Re-check after the lock: a same-key request may have committed meanwhile.
    previous = _replay(session, bid, idempotency_key, fingerprint)
    if previous is not None:
        return previous, True
    if session.scalar(select(WarehouseBin.id).where(WarehouseBin.id == bin_id,
            WarehouseBin.business_id == bid, WarehouseBin.warehouse_id == wid)) is None:
        raise DomainError('Bin not found in this warehouse', 404)
    stock = session.scalar(select(BinStock).where(
        BinStock.business_id == bid, BinStock.warehouse_id == wid,
        BinStock.bin_id == bin_id, BinStock.product_id == product.id).with_for_update())
    if stock is None or stock.on_hand == 0:
        raise DomainError('No physical stock of this SKU in the bin', 409)
    # Held units may include units already allocated to tasks/picks; those
    # movements are re-validated against holds when they are confirmed.
    if held_units(session, bid, bin_id, product.id) + quantity > stock.on_hand:
        raise DomainError('Hold exceeds physical bin units not already on hold', 409)
    dialect = session.get_bind().dialect.name
    statement = postgres_insert(QualityHold) if dialect == 'postgresql' else sqlite_insert(QualityHold)
    inserted = session.scalar(statement.values(
        business_id=bid, warehouse_id=wid, bin_id=bin_id, product_id=product.id,
        quantity=quantity, reason=reason, status='active', created_by=actor_id,
        created_at=utcnow(), release_reason='',
        idempotency_key=idempotency_key, request_fingerprint=fingerprint,
    ).on_conflict_do_nothing(index_elements=['business_id', 'idempotency_key'])
     .returning(QualityHold.id))
    if inserted is None:
        previous = _replay(session, bid, idempotency_key, fingerprint)
        if previous is None:
            raise RuntimeError('Idempotency result not visible after concurrent write')
        return previous, True
    hold = session.get(QualityHold, inserted)
    _record(session, hold, actor_id, 'placed', reason)
    return hold, False


def _verify_balance(session, hold):
    physical = session.scalar(select(BinStock.on_hand).where(
        BinStock.business_id == hold.business_id, BinStock.warehouse_id == hold.warehouse_id,
        BinStock.bin_id == hold.bin_id, BinStock.product_id == hold.product_id).with_for_update())
    if physical is None or physical < held_units(session, hold.business_id, hold.bin_id, hold.product_id):
        raise DomainError('Reconcile physical stock before quality disposition', 409)


@posting
def release_hold(session: Session, bid: int, hold_id: int, actor_id: int,
                 reason: str, retry_key: str | None = None) -> QualityHold:
    """Release an active hold after QA disposition; reason is audited."""
    _authorize(session, bid, actor_id)
    reason = _reason(reason, 'Release reason')
    hold = session.scalar(select(QualityHold).where(
        QualityHold.id == hold_id, QualityHold.business_id == bid))
    if hold is None:
        raise DomainError('Quality hold not found', 404)
    _lock_stock(session, bid, hold.warehouse_id, hold.product_id)
    session.refresh(hold)
    if retry_key is not None:
        if not KEY.fullmatch(retry_key):
            raise DomainError('Invalid release key')
        if hold.status == 'released':
            previous = session.scalar(select(QualityHoldEvent).where(
                QualityHoldEvent.business_id == bid, QualityHoldEvent.hold_id == hold.id,
                QualityHoldEvent.kind == 'released', QualityHoldEvent.retry_key == retry_key))
            if previous and previous.actor_id == actor_id and previous.reason == reason:
                return hold
            raise DomainError('Conflicting release request', 409)
    _verify_balance(session, hold)
    result = session.execute(update(QualityHold).where(
        QualityHold.id == hold_id, QualityHold.business_id == bid,
        QualityHold.status == 'active').values(
            status='released', released_by=actor_id, released_at=utcnow(),
            release_reason=reason))
    if result.rowcount != 1:
        raise DomainError('Quality hold is already released', 409)
    session.refresh(hold)
    _record(session, hold, actor_id, 'released', reason, retry_key)
    return hold


@posting
def dispose_hold(session: Session, bid: int, hold_id: int, actor_id: int,
                 reason: str) -> QualityHold:
    """Write off held units (scrap/return-to-vendor) without ever making them available.

    Atomically debits the bin and warehouse ledger, closes the hold and records a
    `quality_disposal` stock movement. Units committed to open tasks or picks
    must be released first so no planned work is silently invalidated.
    """
    _authorize(session, bid, actor_id, disposal=True)
    reason = _reason(reason, 'Disposal reason')
    hold = session.scalar(select(QualityHold).where(
        QualityHold.id == hold_id, QualityHold.business_id == bid))
    if hold is None:
        raise DomainError('Quality hold not found', 404)
    stock = _lock_stock(session, bid, hold.warehouse_id, hold.product_id)
    session.refresh(hold)
    if hold.status != 'active':
        raise DomainError('Quality hold is already released', 409)
    _verify_balance(session, hold)
    qty = hold.quantity
    debited = session.execute(update(BinStock).where(
        BinStock.business_id == bid, BinStock.warehouse_id == hold.warehouse_id,
        BinStock.bin_id == hold.bin_id, BinStock.product_id == hold.product_id,
        BinStock.on_hand - BinStock.allocated >= qty).values(on_hand=BinStock.on_hand - qty))
    if debited.rowcount != 1:
        raise DomainError('Held units are committed to open tasks or picks; cancel them first', 409)
    debited = session.execute(update(StockLevel).where(
        StockLevel.id == stock.id, StockLevel.business_id == bid,
        StockLevel.on_hand - qty >= StockLevel.reserved).values(on_hand=StockLevel.on_hand - qty))
    if debited.rowcount != 1:
        raise DomainError('Disposal would leave open reservations uncovered; '
                          'cancel or reduce orders first', 409)
    session.execute(update(QualityHold).where(QualityHold.id == hold.id).values(
        status='released', released_by=actor_id, released_at=utcnow(),
        release_reason=f'Disposed: {reason}'[:250]))
    code = session.scalar(select(WarehouseBin.code).where(WarehouseBin.id == hold.bin_id))
    session.add(StockMovement(business_id=bid, warehouse_id=hold.warehouse_id,
        product_id=hold.product_id, user_id=actor_id, kind='quality_disposal',
        on_hand_delta=-qty, reserved_delta=0,
        note=f'Hold #{hold.id} bin {code}: {reason}'[:250]))
    _record(session, hold, actor_id, 'disposed', reason)
    session.refresh(hold)
    return hold


def hold_detail(hold: QualityHold, sku: str, bin_code: str) -> dict:
    return {'id': hold.id, 'warehouse_id': hold.warehouse_id, 'bin_id': hold.bin_id,
            'bin_code': bin_code, 'sku': sku, 'quantity': hold.quantity,
            'reason': hold.reason, 'status': hold.status, 'created_by': hold.created_by,
            'created_at': hold.created_at.isoformat(),
            'age_hours': max(0, int((utcnow() - hold.created_at.replace(
                tzinfo=timezone.utc)).total_seconds() // 3600)),
            'released_by': hold.released_by,
            'released_at': hold.released_at.isoformat() if hold.released_at else None,
            'release_reason': hold.release_reason}


def list_holds(session: Session, bid: int, wid: int | None = None,
               status: str | None = None, limit: int = 100, before: int | None = None,
               sku: str | None = None, min_hours: int = 0) -> list[dict]:
    if status not in (None, 'active', 'released'):
        raise DomainError('Invalid hold status')
    q = (select(QualityHold, Product.sku, WarehouseBin.code)
         .join(Product, Product.id == QualityHold.product_id)
         .join(WarehouseBin, WarehouseBin.id == QualityHold.bin_id)
         .where(QualityHold.business_id == bid, Product.business_id == bid,
                WarehouseBin.business_id == bid))
    if wid is not None:
        q = q.where(QualityHold.warehouse_id == wid)
    if status is not None:
        q = q.where(QualityHold.status == status)
    if min_hours:
        q = q.where(QualityHold.created_at <= utcnow() - timedelta(hours=min_hours))
    if before is not None:
        q = q.where(QualityHold.id < before)
    if sku:
        q = q.where(Product.sku == sku.strip().upper())
    rows = session.execute(q.order_by(QualityHold.id.desc()).limit(min(200, max(1, limit))))
    return [hold_detail(h, sku, code) for h, sku, code in rows]


def history(session, bid, hold_id):
    events = session.scalars(select(QualityHoldEvent).join(QualityHold).where(
        QualityHoldEvent.business_id == bid, QualityHold.business_id == bid,
        QualityHold.id == hold_id).order_by(QualityHoldEvent.id)).all()
    if not events:
        raise DomainError('Quality history not found', 404)
    return [dict(kind=e.kind, actor_id=e.actor_id, reason=e.reason,
                 occurred_at=e.occurred_at.isoformat()) for e in events]
