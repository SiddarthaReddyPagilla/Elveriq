"""Adjustments and counts cannot bypass quarantine; disposal is the audited path."""
from sqlalchemy import select

from dispatchforge_app.models import BinStock, QualityHold, StockLevel, StockMovement, User
from tests_web.test_quality_holds import hold, placed, release
from tests_web.test_stock_availability import lot, order
from tests_web.test_warehouse_execution import client, endpoint, task  # noqa: F401


def adjust(client, h, wid, delta):
    return client.post('/api/stock/adjust', headers=h, json={
        'warehouse_id': wid, 'sku': 'PRODUCT-1', 'delta': delta, 'note': 'Verified count', 'inspected_saleable': delta > 0})


def ledger(client, wid, bin_id):
    with client.test_db.SessionLocal() as s:
        level = s.scalar(select(StockLevel).where(StockLevel.warehouse_id == wid,
                                                  StockLevel.on_hand > 0))
        stock = s.scalar(select(BinStock).where(BinStock.bin_id == bin_id))
        return level.on_hand, level.reserved, stock.on_hand, stock.allocated


def bin_count(client, h, wid, bin_id, counted):
    started = client.post('/api/bin-cycle-counts', headers=h, json={
        'warehouse_id': wid, 'bin_id': bin_id, 'sku': 'PRODUCT-1', 'note': 'QA count'})
    assert started.status_code == 201, started.text
    return client.post(f'/api/bin-cycle-counts/{started.json()["id"]}/post', headers=h,
                       json={'counted_on_hand': counted})


def dispose(client, h, hold_id, reason='Scrapped after failed lab inspection'):
    return client.post(f'/api/quality/holds/{hold_id}/dispose', headers=h, json={'reason': reason})


def test_adjustment_cannot_consume_units_reservations_need(client):
    h, wid, source = placed(client)          # 20 on hand, 10 in A-01, 10 unlocated
    assert hold(client, h, wid, source, 10).status_code == 201
    assert order(client, h, wid, 8).status_code == 201
    assert adjust(client, h, wid, -3).status_code == 409
    assert adjust(client, h, wid, -2).status_code == 200
    assert adjust(client, h, wid, 5).status_code == 200    # receipts always post
    assert ledger(client, wid, source) == (23, 8, 10, 0)


def test_warehouse_count_cannot_strand_reservations_on_held_stock(client):
    h, wid, source = placed(client)
    assert hold(client, h, wid, source, 10).status_code == 201
    assert order(client, h, wid, 8).status_code == 201
    started = client.post('/api/cycle-counts', headers=h, json={'warehouse_id': wid, 'sku': 'PRODUCT-1'})
    assert started.status_code == 201, started.text
    cid = started.json()['id']
    denied = client.post(f'/api/cycle-counts/{cid}/post', headers=h, json={'counted_on_hand': 17})
    assert denied.status_code == 409, denied.text
    assert ledger(client, wid, source)[0] == 20


def test_bin_count_cannot_erase_quarantined_units(client):
    h, wid, source = placed(client)
    hid = hold(client, h, wid, source, 6).json()['id']
    denied = bin_count(client, h, wid, source, 5)
    assert denied.status_code == 409 and 'quality-held' in denied.json()['error']
    assert ledger(client, wid, source) == (20, 0, 10, 0)
    assert release(client, h, hid).status_code == 200
    cid = client.get('/api/bin-cycle-counts').json()[0]['id']   # rejected count stays open
    posted = client.post(f'/api/bin-cycle-counts/{cid}/post', headers=h, json={'counted_on_hand': 5})
    assert posted.status_code == 200, posted.text
    assert ledger(client, wid, source) == (15, 0, 5, 0)


def test_owner_bin_count_remains_correction_path_for_recalled_bin(client):
    h, wid, source = placed(client)
    lot(client, h, wid, source)
    posted = bin_count(client, h, wid, source, 8)
    assert posted.status_code == 200, posted.text
    assert ledger(client, wid, source) == (18, 0, 8, 0)


def test_disposal_writes_off_held_units_atomically_with_audit(client):
    h, wid, source = placed(client)
    hid = hold(client, h, wid, source, 4).json()['id']
    done = dispose(client, h, hid)
    assert done.status_code == 200, done.text
    assert done.json() == {'id': hid, 'status': 'released', 'disposed_units': 4}
    assert ledger(client, wid, source) == (16, 0, 6, 0)
    assert dispose(client, h, hid).status_code == 409
    with client.test_db.SessionLocal() as s:
        record = s.get(QualityHold, hid)
        assert record.release_reason.startswith('Disposed: Scrapped')
        movement = s.scalar(select(StockMovement).order_by(StockMovement.id.desc()))
        assert (movement.kind, movement.on_hand_delta) == ('quality_disposal', -4)
        assert f'Hold #{hid} bin A-01' in movement.note


def test_disposal_refuses_units_committed_to_open_work(client):
    h, wid, source = placed(client)
    dest = endpoint(client, h, 'QC-DEST')
    assert task(client, h, wid, dest, 8, kind='move', source=source, key='committed-move').status_code == 201
    hid = hold(client, h, wid, source, 4).json()['id']
    assert dispose(client, h, hid).status_code == 409
    assert ledger(client, wid, source) == (20, 0, 10, 8)


def test_disposal_is_owner_only(client):
    h, wid, source = placed(client)
    hid = hold(client, h, wid, source, 4).json()['id']
    with client.test_db.SessionLocal() as s:
        s.scalar(select(User).where(User.email == 'owner@example.com')).role = 'manager'
        s.commit()
    assert dispose(client, h, hid).status_code == 403
    assert ledger(client, wid, source) == (20, 0, 10, 0)
