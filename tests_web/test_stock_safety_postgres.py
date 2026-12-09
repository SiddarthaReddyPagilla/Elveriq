"""PostgreSQL concurrency checks for quality holds and restriction-aware writers.

Run with ELVERIQ_TEST_POSTGRES_URL pointing at a disposable database; each test
uses its own schema (see tests_web/test_transfers_postgres.pg_store).
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier, Event
import time

from sqlalchemy import func, select

from dispatchforge_app.errors import DomainError
from dispatchforge_app.inventory_service import apply_stock_delta
from dispatchforge_app.models import BinStock, CustomerOrder, QualityHold, StockLevel
from dispatchforge_app.order_service import create_order
from dispatchforge_app.quality_service import place_hold
from dispatchforge_app.warehouse_execution import (claim_task, complete_task, create_bin,
                                                   create_task, start_task)
from tests_web.test_transfers_postgres import pg_store  # noqa: F401

REASON = 'Suspected contamination on inbound pallet'


def _placed(factory, bid, uid, wid, qty=10):
    """All `qty` units of BOX (warehouse on_hand=10) placed in bin PICK-A."""
    with factory.begin() as s:
        bin_id = create_bin(s, bid, wid, 'PICK-A').id
        task, _ = create_task(s, bid, wid, 'BOX', 'putaway', bin_id, qty, uid,
                              idempotency_key='seed-putaway-key')
        tid = task.id
    for step in (claim_task, start_task):
        with factory.begin() as s:
            step(s, bid, tid, uid)
    with factory.begin() as s:
        complete_task(s, bid, tid, uid, 'BOX', 'PICK-A')
    return bin_id


def _run(*workers):
    with ThreadPoolExecutor(max_workers=len(workers)) as pool:
        futures = [pool.submit(w) for w in workers]
        return [f.result(timeout=20) for f in futures]


def _status(fn):
    try:
        return fn()
    except DomainError as error:
        return error.status


def _due():
    return (date.today() + timedelta(days=1)).isoformat()


def test_hold_committing_during_order_reservation_is_respected_postgres(pg_store):
    factory, _, (bid, uid, wid, _) = pg_store
    bin_id = _placed(factory, bid, uid, wid)
    locked = Event()

    def hold_all():
        with factory.begin() as s:
            place_hold(s, bid, wid, bin_id, 'BOX', 10, REASON, uid, 'race-hold-order')
            locked.set()
            time.sleep(0.8)          # keep the stock-row lock while the order arrives
        return 'held'

    def reserve():
        locked.wait(timeout=10)
        def go():
            with factory.begin() as s:
                create_order(s, bid, wid, 'Race Buyer', _due(), [{'sku': 'BOX', 'quantity': 5}], uid)
            return 'reserved'
        return _status(go)

    assert _run(hold_all, reserve) == ['held', 409]
    with factory() as s:
        assert s.scalar(select(StockLevel.reserved).where(StockLevel.warehouse_id == wid)) == 0
        assert s.scalar(select(func.count(CustomerOrder.id))) == 0


def test_hold_committing_during_negative_adjustment_is_respected_postgres(pg_store):
    factory, _, (bid, uid, wid, _) = pg_store
    with factory.begin() as s:
        apply_stock_delta(s, bid, wid, 'BOX', 10, 'receive', 'more stock', uid)   # 20 on hand
    bin_id = _placed(factory, bid, uid, wid)                                       # 10 placed
    with factory.begin() as s:
        create_order(s, bid, wid, 'Buyer', _due(), [{'sku': 'BOX', 'quantity': 8}], uid)
    locked = Event()

    def hold_all():
        with factory.begin() as s:
            place_hold(s, bid, wid, bin_id, 'BOX', 10, REASON, uid, 'race-hold-adjust')
            locked.set()
            time.sleep(0.8)
        return 'held'

    def write_off():
        locked.wait(timeout=10)
        def go():
            with factory.begin() as s:
                apply_stock_delta(s, bid, wid, 'BOX', -5, 'adjust', 'damaged', uid)
            return 'adjusted'
        return _status(go)

    # After the hold only 10 unrestricted units remain for 8 reserved: -5 must fail.
    assert _run(hold_all, write_off) == ['held', 409]
    with factory() as s:
        assert s.scalar(select(StockLevel.on_hand).where(StockLevel.warehouse_id == wid)) == 20


def test_concurrent_same_key_holds_create_one_record_postgres(pg_store):
    factory, _, (bid, uid, wid, _) = pg_store
    bin_id = _placed(factory, bid, uid, wid)
    barrier = Barrier(2)

    def worker():
        barrier.wait(timeout=10)
        with factory.begin() as s:
            hold, _ = place_hold(s, bid, wid, bin_id, 'BOX', 4, REASON, uid, 'same-key-hold-01')
            return hold.id

    first, second = _run(worker, worker)
    assert first == second
    with factory() as s:
        assert s.scalar(select(func.count(QualityHold.id))) == 1


def test_concurrent_holds_never_exceed_physical_units_postgres(pg_store):
    factory, _, (bid, uid, wid, _) = pg_store
    bin_id = _placed(factory, bid, uid, wid)
    barrier = Barrier(2)

    def worker(key):
        def go():
            barrier.wait(timeout=10)
            with factory.begin() as s:
                return place_hold(s, bid, wid, bin_id, 'BOX', 6, REASON, uid, key)[0].id
        return lambda: _status(go)

    results = _run(worker('parallel-hold-a1'), worker('parallel-hold-b2'))
    assert sorted(r == 409 for r in results) == [False, True]
    with factory() as s:
        assert s.scalar(select(func.sum(QualityHold.quantity))) == 6


def test_racing_hold_and_move_never_let_held_units_leave_bin_postgres(pg_store):
    """Whichever commits first, held units never physically leave the bin.

    Hold first -> the move cannot be planned. Move first -> the hold may still
    quarantine the allocated units (QA overrides planned work) and the move is
    refused at scan time.
    """
    factory, _, (bid, uid, wid, _) = pg_store
    bin_id = _placed(factory, bid, uid, wid)
    with factory.begin() as s:
        dest = create_bin(s, bid, wid, 'PICK-B').id
    barrier = Barrier(2)

    def hold():
        barrier.wait(timeout=10)
        with factory.begin() as s:
            return place_hold(s, bid, wid, bin_id, 'BOX', 8, REASON, uid, 'hold-vs-move-01')[0].id

    def move():
        barrier.wait(timeout=10)
        with factory.begin() as s:
            return create_task(s, bid, wid, 'BOX', 'move', dest, 5, uid, from_bin_id=bin_id,
                               idempotency_key='move-vs-hold-01')[0].id

    hold_id, move_id = _run(lambda: _status(hold), lambda: _status(move))
    assert hold_id != 409
    if move_id != 409:
        for step in (claim_task, start_task):
            with factory.begin() as s:
                step(s, bid, move_id, uid)
        def finish():
            with factory.begin() as s:
                complete_task(s, bid, move_id, uid, 'BOX', 'PICK-B', 'PICK-A')
        assert _status(finish) == 409
    with factory() as s:
        stock = s.scalar(select(BinStock).where(BinStock.bin_id == bin_id))
        assert stock.on_hand == 10
