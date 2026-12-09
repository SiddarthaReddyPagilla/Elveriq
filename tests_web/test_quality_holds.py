"""Quality hold (quarantine) lifecycle, authorization, idempotency and tenancy."""
from sqlalchemy import select

from dispatchforge_app.models import BinStock, QualityHold, StockLevel, User
from tests_web.test_warehouse_execution import client, prepare, task, complete  # noqa: F401
from tests_web.test_warehouse_web import register


def placed(client, qty=10):
    """Owner workspace with `qty` units of PRODUCT-1 placed in bin A-01."""
    h, wid, source = prepare(client)
    created = task(client, h, wid, source, qty, key='placement-task-01')
    assert created.status_code == 201, created.text
    tid = created.json()['id']
    assert client.post(f'/api/tasks/{tid}/claim', headers=h).status_code == 200
    assert client.post(f'/api/tasks/{tid}/start', headers=h).status_code == 200
    assert complete(client, h, tid).status_code == 200
    return h, wid, source


def hold(client, h, wid, bin_id, qty, key='quality-hold-0001', reason='Suspected water damage on pallet'):
    return client.post('/api/quality/holds', headers={**h, 'Idempotency-Key': key}, json={
        'warehouse_id': wid, 'bin_id': bin_id, 'sku': 'PRODUCT-1',
        'quantity': qty, 'reason': reason})


def release(client, h, hold_id, reason='Laboratory confirmed product is safe'):
    return client.post(f'/api/quality/holds/{hold_id}/release', headers=h, json={'reason': reason})


def test_hold_lifecycle_is_audited_and_never_posts_stock(client):
    h, wid, source = placed(client)

    def ledger():
        with client.test_db.SessionLocal() as s:
            return (s.execute(select(StockLevel.id, StockLevel.on_hand, StockLevel.reserved)
                              .order_by(StockLevel.id)).all(),
                    s.execute(select(BinStock.id, BinStock.on_hand, BinStock.allocated)
                              .order_by(BinStock.id)).all())
    before = ledger()
    created = hold(client, h, wid, source, 4)
    assert created.status_code == 201, created.text
    assert created.json()['replayed'] is False
    hid = created.json()['id']
    rows = client.get('/api/quality/holds?status=active').json()
    assert [(r['id'], r['bin_code'], r['quantity']) for r in rows] == [(hid, 'A-01', 4)]
    assert ledger() == before
    assert release(client, h, hid, 'short').status_code == 422
    done = release(client, h, hid)
    assert done.status_code == 200 and done.json()['status'] == 'released'
    assert release(client, h, hid).status_code == 409
    row = client.get('/api/quality/holds').json()[0]
    assert row['release_reason'] == 'Laboratory confirmed product is safe'
    assert row['released_by'] is not None and row['released_at'] is not None
    assert client.get('/api/quality/holds?status=active').json() == []


def test_hold_is_idempotent_and_rejects_key_reuse(client):
    h, wid, source = placed(client)
    first = hold(client, h, wid, source, 3)
    again = hold(client, h, wid, source, 3)
    assert again.status_code == 201 and again.json() == {**first.json(), 'replayed': True}
    assert hold(client, h, wid, source, 2).status_code == 409
    assert client.post('/api/quality/holds', headers=h, json={
        'warehouse_id': wid, 'bin_id': source, 'sku': 'PRODUCT-1', 'quantity': 1,
        'reason': 'Missing idempotency key'}).status_code == 400
    with client.test_db.SessionLocal() as s:
        assert len(s.scalars(select(QualityHold)).all()) == 1


def test_hold_cannot_exceed_physical_bin_units(client):
    h, wid, source = placed(client, qty=10)
    assert hold(client, h, wid, source, 11, key='too-many-hold-01').status_code == 409
    assert hold(client, h, wid, source, 7, key='first-hold-0001').status_code == 201
    assert hold(client, h, wid, source, 4, key='second-hold-001').status_code == 409
    assert hold(client, h, wid, source, 3, key='third-hold-0001').status_code == 201


def test_hold_requires_manager_and_stays_inside_tenant(client):
    h, wid, source = placed(client)
    hid = hold(client, h, wid, source, 2).json()['id']
    assert client.post('/api/quality/holds', json={
        'warehouse_id': wid, 'bin_id': source, 'sku': 'PRODUCT-1', 'quantity': 1,
        'reason': 'No CSRF token supplied'}).status_code == 403
    assert hold(client, h, wid, 999999, 1, key='unknown-bin-001').status_code == 404
    assert hold(client, h, 999999, source, 1, key='unknown-wh-0001').status_code == 404
    with client.test_db.SessionLocal() as s:
        owner = s.scalar(select(User).where(User.email == 'owner@example.com'))
        owner.role = 'staff'
        s.commit()
    assert hold(client, h, wid, source, 1, key='staff-attempt-01').status_code == 403
    assert release(client, h, hid).status_code == 403
    assert client.get('/api/quality/holds').status_code == 200
    h2 = register(client, 'Other tenant', 'quality-other@example.com')
    assert client.get('/api/quality/holds').json() == []
    assert release(client, h2, hid).status_code == 404
    other_wid = client.get('/api/warehouses').json()[0]['id']
    assert hold(client, h2, other_wid, source, 1, key='cross-tenant-01').status_code == 404
