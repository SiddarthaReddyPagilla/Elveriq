"""Each integration test runs in pg_store's disposable, isolated schema."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from time import monotonic, sleep

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from dispatchforge_app.errors import DomainError
from dispatchforge_app.models import BinStock, StockLevel, InventoryTransfer, QualityHold
from dispatchforge_app.order_service import create_order
from dispatchforge_app.outbound_service import plan_pick, claim_pick, start_pick, scan_pick
from dispatchforge_app.quality_service import place_hold
from dispatchforge_app.transfer_service import transfer_stock
from tests_web.test_outbound_postgres import prepare
from tests_web.test_stock_safety_postgres import _placed, _due, REASON
from tests_web.test_transfers_postgres import pg_store


def blocked_writer(factory, quarantine, post):
    """Observe a real lock wait before committing the hold. Never rely on scheduling delays."""
    pid = Queue()
    def worker():
        with factory.begin() as session:
            session.execute(text("SET LOCAL lock_timeout = '10s'"))
            pid.put(session.scalar(text('SELECT pg_backend_pid()')))
            post(session)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with factory.begin() as owner:
            quarantine(owner)
            future = pool.submit(worker)
            waiter = pid.get(timeout=5)
            deadline = monotonic() + 5
            while not owner.scalar(text(
                    'SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))'), {'pid': waiter}):
                if future.done():
                    future.result()
                    pytest.fail('Writer bypassed stock lock')
                assert monotonic() < deadline
                sleep(0.02)
        with pytest.raises(DomainError) as error:
            future.result(timeout=10)
        assert error.value.status == 409


def test_hold_during_pick_confirmation(pg_store):
    factory, bid, uid, wid, src, oid, line = prepare(pg_store)
    with factory.begin() as db:
        pick, _ = plan_pick(db, bid, oid, line, src, 8, uid, 'quality-pick-plan')
        claim_pick(db, bid, pick.id, uid)
        start_pick(db, bid, pick.id, uid)
    blocked_writer(factory,
        lambda db: place_hold(db, bid, wid, src, 'BOX', 5, REASON, uid, 'hold-before-pick'),
        lambda db: scan_pick(db, bid, pick.id, uid, 'BOX', 'PG-PICK'))
    with factory() as db:
        assert db.execute(select(BinStock.on_hand, BinStock.allocated)).one() == (10, 8)


def test_hold_during_transfer_posting(pg_store):
    factory, _, (bid, uid, wid, dst) = pg_store
    src = _placed(factory, bid, uid, wid, 5)
    with factory.begin() as db:
        create_order(db, bid, wid, 'Buyer', _due(), [{'sku': 'BOX', 'quantity': 5}], uid)
    blocked_writer(factory,
        lambda db: place_hold(db, bid, wid, src, 'BOX', 5, REASON, uid, 'hold-before-transfer'),
        lambda db: transfer_stock(db, bid, wid, dst, 'BOX', 5, '', uid, 'quality-transfer'))
    with factory() as db:
        assert db.scalar(select(InventoryTransfer.id)) is None
        assert sorted(db.scalars(select(StockLevel.on_hand))) == [0, 10]


def test_lock_timeout_leaves_no_partial_hold(pg_store):
    factory, _, (bid, uid, wid, _) = pg_store
    src = _placed(factory, bid, uid, wid)
    with factory.begin() as db:
        db.scalar(select(StockLevel).where(StockLevel.warehouse_id == wid).with_for_update())
        with pytest.raises(DBAPIError) as error, factory.begin() as other:
            other.execute(text("SET LOCAL lock_timeout = '150ms'"))
            place_hold(other, bid, wid, src, 'BOX', 1, REASON, uid, 'timeout-test')
        assert error.value.orig.sqlstate == '55P03'
    with factory() as db:
        assert db.scalar(select(QualityHold.id)) is None


def test_quality_sql_upgrade_and_immutable_backfill(pg_store):
    factory, engine, (bid, uid, wid, _) = pg_store
    src = _placed(factory, bid, uid, wid)
    migrations = Path(__file__).resolve().parents[1] / 'migrations'
    with engine.connect().execution_options(isolation_level='AUTOCOMMIT') as conn:
        schema = conn.scalar(text('SELECT current_schema()'))
        assert schema.startswith('elveriq_transfer_')
        conn.exec_driver_sql('DROP TABLE quality_hold_events, quality_holds')
        conn.exec_driver_sql((migrations / '20261208_quality_holds.sql').read_text())
        conn.execute(text("""INSERT INTO quality_holds
            (business_id, warehouse_id, bin_id, product_id, quantity, reason, status,
             created_by, idempotency_key, request_fingerprint)
            SELECT :bid, :wid, :src, id, 2, 'Inspection pending', 'active',
                   :uid, 'legacy-hold', repeat('a', 64) FROM products WHERE business_id=:bid"""),
            dict(bid=bid, wid=wid, src=src, uid=uid))
        conn.exec_driver_sql((migrations / '20261217_quality_events.sql').read_text())
        from scripts.check_schema_readiness import quality_gaps
        assert quality_gaps(engine) == []
        assert conn.scalar(text('SELECT kind FROM quality_hold_events')) == 'placed'
        with pytest.raises(DBAPIError, match='append only'):
            conn.exec_driver_sql('DELETE FROM quality_hold_events')
        assert conn.scalar(text('SELECT count(*) FROM quality_hold_events')) == 1
