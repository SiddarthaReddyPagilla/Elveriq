"""Stock-safety visibility: APIs and dashboard expose the shared availability numbers."""
from tests_web.test_quality_holds import hold, placed
from tests_web.test_stock_availability import lot
from tests_web.test_warehouse_execution import client  # noqa: F401
from tests_web.test_warehouse_web import register


def test_availability_api_separates_ledger_from_observed_lot_units(client):
    h, wid, source = placed(client)
    assert hold(client, h, wid, source, 3).status_code == 201
    row = client.get(f'/api/inventory/availability?warehouse_id={wid}').json()[0]
    assert {k: row[k] for k in ('on_hand', 'reserved', 'placed', 'unlocated', 'quality_held',
                                'lot_restricted', 'blocked', 'available_to_promise')} == {
        'on_hand': 20, 'reserved': 0, 'placed': 10, 'unlocated': 10, 'quality_held': 3,
        'lot_restricted': 0, 'blocked': 3, 'available_to_promise': 17}
    lot(client, h, wid, source, qty=2)
    row = client.get('/api/inventory/availability?sku=product-1').json()[0]
    assert (row['lot_restricted'], row['quality_held'], row['available_to_promise']) == (10, 0, 10)
    assert row['observed_restricted_lot_units'] == 2
    assert row['observed_lot_units_are_advisory'] is True


def test_bin_stock_and_inventory_views_use_shared_availability(client):
    h, wid, source = placed(client)
    assert hold(client, h, wid, source, 4).status_code == 201
    bin_row = client.get('/api/locations/stock').json()[0]
    assert (bin_row['quality_held'], bin_row['lot_restricted'], bin_row['available']) == (4, False, 6)
    inventory = client.get('/api/inventory').json()[0]
    assert (inventory['on_hand'], inventory['restricted'], inventory['available']) == (20, 4, 16)
    lot(client, h, wid, source)
    bin_row = client.get('/api/locations/stock').json()[0]
    assert (bin_row['lot_restricted'], bin_row['available']) == (True, 0)
    assert client.get('/api/inventory').json()[0]['available'] == 10


def test_replenishment_treats_restricted_stock_as_unavailable(client):
    h, wid, source = placed(client)
    assert client.get('/api/replenishment').json() == []
    lot(client, h, wid, source)
    assert client.post('/api/stock/adjust', headers=h, json={
        'warehouse_id': wid, 'sku': 'PRODUCT-1', 'delta': -6, 'note': 'Damaged'}).status_code == 200
    suggestion = client.get('/api/replenishment').json()[0]
    assert suggestion['sku'] == 'PRODUCT-1' and suggestion['available'] == 4


def test_availability_is_tenant_scoped_and_demo_readable(client):
    h, wid, source = placed(client)
    assert client.get('/api/inventory/availability?demo=true').status_code == 200
    register(client, 'Other tenant', 'visibility-other@example.com')
    other = client.get('/api/inventory/availability').json()
    assert all(row['warehouse_id'] != wid for row in other)
    assert client.get(f'/api/inventory/availability?warehouse_id={wid}').status_code == 404


def test_dashboard_renders_stock_safety_panel(client):
    register(client)
    html = client.get('/app').text
    assert 'id="stock-safety"' in html and '/static/stock_safety.js' in html
    script = client.get('/static/stock_safety.js')
    assert script.status_code == 200 and '/inventory/availability' in script.text
