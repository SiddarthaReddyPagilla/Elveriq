"""Lot restrictions are fail-closed for observed recalled / expired stock."""
from datetime import datetime, timezone, timedelta
from sqlalchemy import select, func
from dispatchforge_app.lot_service import (create_lot, observe_lot, recall_lot,
    restore_lot, restricted_bin_expr, restricted_locations, restriction_summary,
    lot_detail, list_lots)
from dispatchforge_app.models import BinStock
from test_lot_traceability import s  # shared isolated two-tenant fixture
from dispatchforge_app.errors import DomainError
import pytest

def count_restricted(session):
    return session.scalar(select(func.count(BinStock.id)).where(restricted_bin_expr()))

def test_expired_observation_blocks_only_the_correct_tenant(s):
    past=datetime.now(timezone.utc)-timedelta(days=3)
    lot,_=create_lot(s,1,'SKU-1','EXP-ONE','',None,past,1)
    assert count_restricted(s)==0
    observe_lot(s,1,lot.id,1,1,3,1)
    assert count_restricted(s)==1
    rows=restricted_locations(s,1)
    assert len(rows)==1 and rows[0]['reason']=='expired'
    assert restricted_locations(s,2)==[]
    assert lot_detail(s,1,lot.id)['exposure']=='expired'
    assert list_lots(s,1)[0]['exposure']=='expired'
    assert restriction_summary(s,1)['restricted_bin_skus']==1
    assert restriction_summary(s,2)['restricted_bin_skus']==0

def test_recalled_then_released_bin_becomes_eligible(s):
    lot,_=create_lot(s,1,'SKU-1','RECALL-ONE','',None,None,1)
    observe_lot(s,1,lot.id,1,1,2,1)
    assert count_restricted(s)==0
    recall_lot(s,1,lot.id,1,'Supplier declared recall')
    assert count_restricted(s)==1
    assert restriction_summary(s,1)['recalled_observations']==1
    restore_lot(s,1,lot.id,1,'Supplier inspection cleared')
    assert count_restricted(s)==0

def test_unknown_expiry_is_not_implicitly_expired(s):
    lot,_=create_lot(s,1,'SKU-1','UNKNOWN-ONE','',None,None,1)
    observe_lot(s,1,lot.id,1,1,5,1)
    assert count_restricted(s)==0
    assert lot_detail(s,1,lot.id)['exposure']=='unknown'

def test_cross_workspace_restriction_scope_and_invalid_filters(s):
    lot,_=create_lot(s,1,'SKU-1','LOT-1','',None,None,1)
    observe_lot(s,1,lot.id,1,1,2,1)
    recall_lot(s,1,lot.id,1,'Quality assurance recall')
    with pytest.raises(DomainError):restricted_locations(s,2,warehouse_id=1)
    with pytest.raises(DomainError):restriction_summary(s,2,warehouse_id=1)
    with pytest.raises(DomainError):restricted_locations(s,1,limit=0)
    assert restricted_locations(s,1,warehouse_id=1)[0]['lot_code']=='LOT-1'

from tests_web.test_outbound_execution import client, ready, plan, picked


def test_expired_observed_lot_rejects_new_pick_plan(client):
    h,wid,bin_id,order_id,line_id=ready(client)
    expiry=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
    lot=client.post('/api/lots',headers=h,json={
        'sku':'PRODUCT-1','lot_code':'EXP-PLAN','expires_on':expiry})
    assert lot.status_code==200, lot.text
    obs=client.post(f"/api/lots/{lot.json()['id']}/observations",headers=h,
        json={'warehouse_id':wid,'bin_id':bin_id,'quantity':3})
    assert obs.status_code==200, obs.text
    assert plan(client,h,order_id,line_id,bin_id).status_code==409


def test_recall_after_plan_rejects_scan_and_preserves_bin_stock(client):
    h,wid,bin_id,order_id,line_id=ready(client)
    pick=plan(client,h,order_id,line_id,bin_id)
    assert pick.status_code==201,pick.text
    lot=client.post('/api/lots',headers=h,json={
        'sku':'PRODUCT-1','lot_code':'LATE-RECALL'})
    assert lot.status_code==200,lot.text
    lid=lot.json()['id']
    obs=client.post(f'/api/lots/{lid}/observations',headers=h,
        json={'warehouse_id':wid,'bin_id':bin_id,'quantity':2})
    # All stock has been reserved by the pick; observations are non-posting evidence.
    assert obs.status_code==200, obs.text
    recall=client.post(f'/api/lots/{lid}/recall',headers=h,
        json={'reason':'Supplier initiated safety recall'})
    assert recall.status_code==200,recall.text
    p=pick.json()['id']
    assert client.post(f'/api/outbound/picks/{p}/claim',headers=h).status_code==200
    assert client.post(f'/api/outbound/picks/{p}/start',headers=h).status_code==200
    denied=picked_scan=client.post(f'/api/outbound/picks/{p}/scan',headers=h,
        json={'scan_sku':'PRODUCT-1','scan_bin':'PICK-01'})
    assert denied.status_code==409,denied.text
    with client.test_db.SessionLocal() as s:
        stock=s.scalar(select(BinStock).where(BinStock.bin_id==bin_id))
        assert stock.on_hand==20 and stock.allocated==8
