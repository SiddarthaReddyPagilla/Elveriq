"""Quarantined and recalled stock cannot leave its bin via moves, picks or transfers.

Transfers and adjustments can only consume *unlocated* stock, so the leak path
for restricted bin stock is move/unlocate work. These tests cover planning,
late restrictions at scan time, and the transfer/reservation interaction.
"""
from uuid import uuid4

from sqlalchemy import select

from dispatchforge_app.models import BinStock, StockLevel
from tests_web.test_outbound_execution import plan, picked, ready
from tests_web.test_quality_holds import hold, placed, release
from tests_web.test_stock_availability import lot, order
from tests_web.test_warehouse_execution import client, complete, endpoint, task  # noqa: F401


def start(client, h, tid):
    assert client.post(f'/api/tasks/{tid}/claim', headers=h).status_code == 200
    assert client.post(f'/api/tasks/{tid}/start', headers=h).status_code == 200


def bin_row(client, bin_id):
    with client.test_db.SessionLocal() as s:
        stock = s.scalar(select(BinStock).where(BinStock.bin_id == bin_id))
        return stock.on_hand, stock.allocated


def transfer(client, h, src, dst, qty):
    return client.post('/api/transfers', headers={**h, 'Idempotency-Key': str(uuid4())}, json={
        'source_warehouse_id': src, 'destination_warehouse_id': dst,
        'sku': 'PRODUCT-1', 'quantity': qty, 'note': 'Rebalance'})


def test_hold_limits_new_moves_and_unlocates_until_released(client):
    h, wid, source = placed(client)
    dest = endpoint(client, h, 'QC-DEST')
    hid = hold(client, h, wid, source, 7).json()['id']
    assert task(client, h, wid, dest, 4, kind='move', source=source, key='held-move-001').status_code == 409
    assert task(client, h, wid, None, 4, kind='unlocate', source=source, key='held-stage-01').status_code == 409
    ok = task(client, h, wid, dest, 3, kind='move', source=source, key='free-move-0001')
    assert ok.status_code == 201, ok.text
    assert client.post(f'/api/tasks/{ok.json()["id"]}/cancel', headers=h).status_code == 200
    assert release(client, h, hid).status_code == 200
    assert task(client, h, wid, dest, 4, kind='move', source=source, key='after-release-1').status_code == 201


def test_recalled_lot_blocks_moves_and_unlocates_from_bin(client):
    h, wid, source = placed(client)
    dest = endpoint(client, h, 'QC-DEST')
    lot(client, h, wid, source)
    assert task(client, h, wid, dest, 1, kind='move', source=source, key='recall-move-01').status_code == 409
    assert task(client, h, wid, None, 1, kind='unlocate', source=source, key='recall-stage-1').status_code == 409
    assert bin_row(client, source) == (10, 0)


def test_late_hold_stops_planned_move_at_scan_without_stock_change(client):
    h, wid, source = placed(client)
    dest = endpoint(client, h, 'QC-DEST')
    tid = task(client, h, wid, dest, 3, kind='move', source=source, key='late-hold-move').json()['id']
    start(client, h, tid)
    assert hold(client, h, wid, source, 10).status_code == 201
    denied = complete(client, h, tid, target='QC-DEST', source='A-01')
    assert denied.status_code == 409 and 'quality hold' in denied.json()['error']
    assert bin_row(client, source) == (10, 3)
    assert client.post(f'/api/tasks/{tid}/cancel', headers=h).status_code == 200
    assert bin_row(client, source) == (10, 0)


def test_hold_on_other_units_does_not_block_planned_move(client):
    h, wid, source = placed(client)
    dest = endpoint(client, h, 'QC-DEST')
    tid = task(client, h, wid, dest, 3, kind='move', source=source, key='partial-hold-mv').json()['id']
    start(client, h, tid)
    assert hold(client, h, wid, source, 7).status_code == 201
    done = complete(client, h, tid, target='QC-DEST', source='A-01')
    assert done.status_code == 200, done.text
    assert bin_row(client, source) == (7, 0)


def test_late_recall_stops_planned_unlocate(client):
    h, wid, source = placed(client)
    tid = task(client, h, wid, None, 3, kind='unlocate', source=source, key='late-recall-stg').json()['id']
    start(client, h, tid)
    lot(client, h, wid, source)
    denied = complete(client, h, tid, target='UNLOCATED', source='A-01')
    assert denied.status_code == 409, denied.text
    assert bin_row(client, source) == (10, 3)


def test_hold_blocks_new_pick_and_late_hold_blocks_pick_scan(client):
    h, wid, bin_id, order_id, line_id = ready(client)
    pick = plan(client, h, order_id, line_id, bin_id, quantity=4)
    assert pick.status_code == 201, pick.text
    assert hold(client, h, wid, bin_id, 20, key='pick-hold-0001').status_code == 201
    assert plan(client, h, order_id, line_id, bin_id, quantity=4, key='pick-held-key-2').status_code == 409
    scanned = picked(client, h, pick.json()['id'])
    assert scanned.status_code == 409, scanned.text
    assert bin_row(client, bin_id) == (20, 4)


def test_transfer_cannot_strand_reservations_on_restricted_stock(client):
    h, wid, source = placed(client)          # 20 on hand: 10 placed in A-01, 10 unlocated
    other = client.post('/api/warehouses', headers=h, json={'name': 'Second Warehouse'}).json()['id']
    assert hold(client, h, wid, source, 10).status_code == 201
    assert order(client, h, wid, 8).status_code == 201
    # Unrestricted stock 10 must keep covering the 8 reserved units.
    assert transfer(client, h, wid, other, 3).status_code == 409
    moved = transfer(client, h, wid, other, 2)
    assert moved.status_code == 201, moved.text
    with client.test_db.SessionLocal() as s:
        levels = dict(s.execute(select(StockLevel.warehouse_id, StockLevel.on_hand).where(
            StockLevel.warehouse_id.in_((wid, other)))).all())
    assert levels == {wid: 18, other: 2}


def test_restricted_bin_stock_never_reaches_transferable_pool(client):
    h, wid, source = placed(client)
    other = client.post('/api/warehouses', headers=h, json={'name': 'Second Warehouse'}).json()['id']
    lot(client, h, wid, source)
    assert task(client, h, wid, None, 10, kind='unlocate', source=source, key='leak-attempt-1').status_code == 409
    assert transfer(client, h, wid, other, 11).status_code == 409
    assert transfer(client, h, wid, other, 10).status_code == 201
