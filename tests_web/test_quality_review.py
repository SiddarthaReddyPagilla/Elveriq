from sqlalchemy import select
from tests_web.test_quality_holds import client, placed, hold, release
from dispatchforge_app.models import QualityHold, User, BinStock
from tests_web.test_warehouse_web import register


def test_strict_units(client):
    h, wid, src = placed(client)
    for bad in (True, '1', 1.5):
        assert hold(client, h, wid, src, bad).status_code == 422
    assert client.get('/api/quality/holds').json() == []


def test_service_permissions(client):
    import pytest
    from dispatchforge_app.errors import DomainError
    from dispatchforge_app.quality_service import place_hold
    h, wid, src = placed(client)
    with client.test_db.SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == 'owner@example.com'))
        user.role = 'staff'
        db.flush()
        with pytest.raises(DomainError, match='permissions'):
            place_hold(db, user.business_id, wid, src, 'PRODUCT-1', 1,
                       'Damaged packaging', user.id, 'quality-key-0001')


def test_balance_drift(client):
    h, wid, src = placed(client)
    hid = hold(client, h, wid, src, 5).json()['id']
    with client.test_db.SessionLocal() as db:
        db.scalar(select(BinStock).where(BinStock.bin_id == src)).on_hand = 4
        db.commit()
    assert release(client, h, hid).status_code == 409
    assert client.get('/api/quality/holds').json()[0]['status'] == 'active'


def test_event_creation(client):
    from dispatchforge_app.models import QualityHoldEvent
    h, wid, src = placed(client)
    hid = hold(client, h, wid, src, 2).json()['id']
    hold(client, h, wid, src, 2)
    assert release(client, h, hid).status_code == 200
    with client.test_db.SessionLocal() as db:
        assert db.scalars(select(QualityHoldEvent.kind).order_by(QualityHoldEvent.id)).all() == [
            'placed', 'released']


def test_release_retries(client):
    h, wid, src = placed(client)
    hid = hold(client, h, wid, src, 2).json()['id']
    h['Idempotency-Key'] = 'review-release-01'
    assert release(client, h, hid).status_code == 200
    assert release(client, h, hid).status_code == 200
    assert release(client, h, hid, 'Different review').status_code == 409


def test_timeline(client):
    h, wid, src = placed(client)
    hid = hold(client, h, wid, src, 2).json()['id']
    path = f'/api/quality/holds/{hid}/events'
    assert [e['kind'] for e in client.get(path).json()] == ['placed']
    register(client, 'Another business', 'elsewhere@example.com')
    assert client.get(path).status_code == 404


def test_review_paging(client):
    h, wid, src = placed(client)
    ids = [hold(client, h, wid, src, 1, key=f'page-key-{i}').json()['id'] for i in range(3)]
    url = '/api/quality/holds?limit=1&sku=product-1'
    assert client.get(url).json()[0]['id'] == ids[2]
    assert client.get(url + f'&before={ids[2]}').json()[0]['id'] == ids[1]
    assert client.get('/api/quality/holds?sku=other').json() == []


def test_lot_transitions(client):
    from tests_web.test_stock_availability import lot, row
    h, wid, src = placed(client)
    lid = lot(client, h, wid, src, recall=False)
    assert row(client, wid)['blocked'] == 0
    assert client.post(f'/api/lots/{lid}/recall', headers=h,
                       json={'reason': 'Vendor recall notice'}).status_code == 200
    assert row(client, wid)['blocked'] == 10


def test_scan_audit(client):
    from tests_web.test_outbound_execution import ready, plan, picked
    from dispatchforge_app.models import OutboundPickEvent
    h, wid, src, order, line = ready(client)
    pid = plan(client, h, order, line, src, quantity=4).json()['id']
    hold(client, h, wid, src, 20)
    assert picked(client, h, pid).status_code == 409
    with client.test_db.SessionLocal() as db:
        assert db.scalar(select(OutboundPickEvent.id).where(
            OutboundPickEvent.pick_id == pid, OutboundPickEvent.action == 'stock_rejected'))


def test_unsafe_destination(client):
    from tests_web.test_warehouse_execution import task
    from tests_web.test_stock_availability import lot
    h, wid, src = placed(client)
    hid = hold(client, h, wid, src, 1).json()['id']
    assert task(client, h, wid, src, 2).status_code == 409
    release(client, h, hid)
    lot(client, h, wid, src)
    assert task(client, h, wid, src, 2).status_code == 409


def test_late_destination(client):
    from tests_web.test_warehouse_execution import task, complete
    from tests_web.test_movement_transfer_safety import start, bin_row
    h, wid, src = placed(client)
    tid = task(client, h, wid, src, 2).json()['id']
    start(client, h, tid)
    hold(client, h, wid, src, 1)
    assert complete(client, h, tid).status_code == 409
    assert bin_row(client, src) == (10, 0)


def test_bin_eligibility(client):
    from dispatchforge_app.models import WarehouseBin
    h, wid, src = placed(client)
    url = f'/api/locations/stock?eligible_only=true&bin_id={src}&sku=product-1'
    assert client.get(url).json()[0]['available'] == 10
    hold(client, h, wid, src, 4)
    assert client.get(url).json()[0]['available'] == 6
    with client.test_db.SessionLocal() as db:
        db.get(WarehouseBin, src).active = False
        db.commit()
    assert client.get(url).json() == []
    assert client.get('/api/locations/stock').json()[0]['available'] == 0


def test_no_unknown_increases(client):
    from tests_web.test_returns import create_fulfilled
    h = register(client)
    order = create_fulfilled(client, h)
    wid = client.get('/api/warehouses').json()[0]['id']
    assert client.post('/api/returns', headers=h, json=dict(order_id=order, sku='RETURN-1',
        quantity=1, reference='R1', reason='Damaged', inspected_saleable=False)).status_code == 409
    assert client.post('/api/stock/adjust', headers=h, json=dict(warehouse_id=wid,
        sku='RETURN-1', delta=5, note='Unknown')).status_code == 409
    assert client.get('/api/inventory').json()[0]['on_hand'] == 13


def test_pickable_overlap(client):
    from tests_web.test_stock_availability import lot
    h, wid, src = placed(client)
    hold(client, h, wid, src, 4)
    url = '/api/inventory/availability?limit=1'
    assert client.get(url).json()[0]['safe_to_pick'] == 6
    assert client.get(url + '&offset=1').json() == []
    lot(client, h, wid, src)
    row = client.get(url).json()[0]
    assert (row['active_hold_units'], row['blocked'], row['safe_to_pick']) == (4, 10, 0)


def test_queue_export(client):
    h, wid, src = placed(client)
    hold(client, h, wid, src, 1, reason='=dangerous(123)')
    url = '/api/quality/exceptions.csv'
    assert "'=dangerous" in client.get(url).text
    assert 'dangerous' not in client.get(url + '?min_hours=1').text
    with client.test_db.SessionLocal() as db:
        db.scalar(select(User).where(User.email == 'owner@example.com')).role = 'staff'
        db.commit()
    assert client.get(url).status_code == 403


def test_manager_controls(client):
    register(client)
    assert 'id="quality-create"' in client.get('/app').text
    with client.test_db.SessionLocal() as db:
        db.scalar(select(User).where(User.email == 'owner@example.com')).role = 'staff'
        db.commit()
    html = client.get('/app').text
    assert 'id="quality-release"' not in html and 'id="quality-hold-results"' in html


def test_stock_filters(client):
    register(client)
    html = client.get('/app').text
    for field in ('quality-warehouse', 'quality-age', 'quality-refreshed'):
        assert f'id="{field}"' in html
    assert 'Safe to pick' in client.get('/static/stock_safety.js').text


def test_quality_preflight():
    from sqlalchemy import create_engine, text
    from dispatchforge_app.models import Base
    from scripts.check_schema_readiness import quality_gaps, schema_gaps
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    assert schema_gaps(engine) == ([], {})
    assert quality_gaps(engine) == []
    with engine.begin() as connection:
        connection.execute(text('DROP INDEX ix_quality_event_timeline'))
    assert quality_gaps(engine) == ['ix_quality_event_timeline']
    engine.dispose()


def test_recall_lock_order_matches_transfers():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from sqlalchemy.dialects import postgresql
    from dispatchforge_app.lot_service import _lock_observed_stock
    session = Mock()
    _lock_observed_stock(session, 1, SimpleNamespace(id=1, product_id=2))
    statement = session.scalars.call_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert 'ORDER BY stock_levels.id FOR UPDATE' in sql
