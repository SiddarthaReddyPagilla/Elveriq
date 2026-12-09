"""Shared availability: holds and lot restrictions reduce promise-able stock once."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from dispatchforge_app.models import User
from dispatchforge_app.stock_safety import availability
from tests_web.test_quality_holds import hold, placed, release
from tests_web.test_warehouse_execution import client  # noqa: F401
from tests_web.test_warehouse_web import order_request


def lot(client, h, wid, bin_id, qty=2, code='LOT-RECALL', expired=False, recall=True):
    payload = {'sku': 'PRODUCT-1', 'lot_code': code}
    if expired:
        payload['expires_on'] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    created = client.post('/api/lots', headers=h, json=payload)
    assert created.status_code == 200, created.text
    lid = created.json()['id']
    observed = client.post(f'/api/lots/{lid}/observations', headers=h, json={
        'warehouse_id': wid, 'bin_id': bin_id, 'quantity': qty})
    assert observed.status_code == 200, observed.text
    if recall:
        recalled = client.post(f'/api/lots/{lid}/recall', headers=h,
                               json={'reason': 'Supplier issued a safety recall'})
        assert recalled.status_code == 200, recalled.text
    return lid


def row(client, wid):
    with client.test_db.SessionLocal() as s:
        bid = s.scalar(select(User.business_id).where(User.email == 'owner@example.com'))
        return availability(s, bid, wid, 'PRODUCT-1')[0]


def order(client, h, wid, qty):
    return client.post('/api/orders', headers=h, json=order_request(
        wid, [{'sku': 'PRODUCT-1', 'quantity': qty}]))


def test_unrestricted_availability_matches_ledger(client):
    h, wid, _ = placed(client)
    r = row(client, wid)
    assert (r['on_hand'], r['reserved'], r['placed'], r['unlocated']) == (20, 0, 10, 10)
    assert (r['quality_held'], r['lot_restricted'], r['blocked']) == (0, 0, 0)
    assert r['available_to_promise'] == 20
    assert order(client, h, wid, 5).status_code == 201
    assert row(client, wid)['available_to_promise'] == 15


def test_quality_hold_reduces_available_to_promise_until_released(client):
    h, wid, source = placed(client)
    hid = hold(client, h, wid, source, 4).json()['id']
    r = row(client, wid)
    assert (r['quality_held'], r['blocked'], r['available_to_promise']) == (4, 4, 16)
    assert order(client, h, wid, 17).status_code == 409
    assert order(client, h, wid, 16).status_code == 201
    assert row(client, wid)['available_to_promise'] == 0
    assert release(client, h, hid).status_code == 200
    assert row(client, wid)['available_to_promise'] == 4


def test_recalled_lot_blocks_whole_bin_without_double_counting_holds(client):
    h, wid, source = placed(client)
    assert hold(client, h, wid, source, 4).status_code == 201
    lot(client, h, wid, source, qty=2)
    r = row(client, wid)
    # Hold units sit inside the restricted bin: counted once, as lot-restricted.
    assert (r['lot_restricted'], r['quality_held'], r['blocked']) == (10, 0, 10)
    assert r['available_to_promise'] == 10
    assert r['observed_restricted_lot_units'] == 2
    assert r['observed_lot_units_are_advisory'] is True
    assert order(client, h, wid, 11).status_code == 409
    assert order(client, h, wid, 10).status_code == 201


def test_expired_lot_restricts_whole_bin(client):
    h, wid, source = placed(client)
    lot(client, h, wid, source, code='LOT-OLD', expired=True, recall=False)
    r = row(client, wid)
    assert (r['lot_restricted'], r['blocked'], r['available_to_promise']) == (10, 10, 10)
    assert order(client, h, wid, 11).status_code == 409


def test_restored_lot_returns_stock_to_availability(client):
    h, wid, source = placed(client)
    lid = lot(client, h, wid, source)
    assert row(client, wid)['available_to_promise'] == 10
    restored = client.post(f'/api/lots/{lid}/restore', headers=h,
                           json={'reason': 'Recall withdrawn by supplier'})
    assert restored.status_code == 200, restored.text
    assert row(client, wid)['available_to_promise'] == 20
