from sqlalchemy import select
from tests_web.test_quality_holds import client, placed, hold, release
from dispatchforge_app.models import QualityHold, User, BinStock
from tests_web.test_warehouse_web import register


def test_strict_units(client):
    h, wid, src = placed(client)
    for bad in (True, '1', 1.5):
        assert hold(client, h, wid, src, bad).status_code == 422
    assert client.get('/api/quality/holds').json() == []
