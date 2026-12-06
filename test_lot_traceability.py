
"""Non-posting lot identity, physical evidence and recall constraints."""
import pytest
from datetime import datetime,timezone,timedelta
from sqlalchemy import create_engine,select,func
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from dispatchforge_app.models import (Base,Business,User,Product,Warehouse,WarehouseBin,
    BinStock,StockLevel,StockMovement,InventoryLotEvent)
from dispatchforge_app.lot_service import (create_lot,observe_lot,recall_lot,restore_lot,
    list_lots,lot_observations,lot_events,expiry_metrics,recalled_bin_expr)
from dispatchforge_app.errors import DomainError

@pytest.fixture
def s():
    engine=create_engine('sqlite+pysqlite:///:memory:',connect_args={'check_same_thread':False},poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        for n in (1,2):
            session.add(Business(id=n,slug=f'tenant-{n}',name=f'Tenant {n}'))
            session.add(User(id=n,business_id=n,email=f'user{n}@test.local',password_hash='x',role='owner'))
            session.add(Warehouse(id=n,business_id=n,name=f'Warehouse {n}'))
            session.add(Product(id=n,business_id=n,sku='SKU-1',name='Test SKU'))
            session.add(WarehouseBin(id=n,business_id=n,warehouse_id=n,code='A1'))
        session.flush()
        for n in (1,2):
            session.add(BinStock(business_id=n,warehouse_id=n,bin_id=n,product_id=n,on_hand=20,allocated=2))
            session.add(StockLevel(business_id=n,warehouse_id=n,product_id=n,on_hand=20,reserved=2))
        session.commit();yield session
    engine.dispose()

def test_lot_register_replay_and_conflicts(s):
    dt=datetime(2027,1,1,tzinfo=timezone.utc)
    lot,replay=create_lot(s,1,'SKU-1','batch.a','Maker',None,dt,1)
    assert not replay and lot.lot_code=='BATCH.A'
    same,replay=create_lot(s,1,'sku-1','batch.a','Maker',None,dt,1)
    assert replay and same.id==lot.id
    with pytest.raises(DomainError):create_lot(s,1,'SKU-1','batch.a','Wrong',None,dt,1)
    assert len(lot_events(s,1,lot.id))==1

def test_bin_observations_cannot_create_phantom_stock(s):
    lot,_=create_lot(s,1,'SKU-1','B1','',None,None,1)
    o,again=observe_lot(s,1,lot.id,1,1,15,1)
    assert not again
    assert observe_lot(s,1,lot.id,1,1,15,1)[1]
    other,_=create_lot(s,1,'SKU-1','B2','',None,None,1)
    with pytest.raises(DomainError):observe_lot(s,1,other.id,1,1,6,1)
    assert observe_lot(s,1,other.id,1,1,5,1)[0].quantity==5
    with pytest.raises(DomainError):observe_lot(s,1,other.id,2,2,1,1)
    assert len(lot_observations(s,1,lot.id))==1
    assert s.scalar(select(func.count(StockMovement.id)))==0

def test_recall_blocks_bin_and_requires_reason(s):
    lot,_=create_lot(s,1,'SKU-1','B-RECALL','',None,None,1)
    observe_lot(s,1,lot.id,1,1,3,1)
    assert s.scalar(select(func.count(BinStock.id)).where(recalled_bin_expr()))==0
    recall_lot(s,1,lot.id,1,'Supplier safety alert')
    assert s.scalar(select(func.count(BinStock.id)).where(recalled_bin_expr()))==1
    with pytest.raises(DomainError):observe_lot(s,1,lot.id,1,1,4,1)
    with pytest.raises(DomainError):restore_lot(s,1,lot.id,1,'short')
    restore_lot(s,1,lot.id,1,'Inspection completed and cleared')
    assert s.scalar(select(func.count(BinStock.id)).where(recalled_bin_expr()))==0
    assert [e['action'] for e in lot_events(s,1,lot.id)][:2]==['restored','recalled']

def test_tenant_isolation_and_expiry(s):
    expired=datetime.now(timezone.utc)-timedelta(days=1)
    lot,_=create_lot(s,1,'SKU-1','EXPIRED','',None,expired,1)
    assert expiry_metrics(s,1)['expired']==1
    assert expiry_metrics(s,2)['expired']==0
    assert list_lots(s,2)==[]
    with pytest.raises(DomainError):lot_observations(s,2,lot.id)
    with pytest.raises(DomainError):recall_lot(s,2,lot.id,2,'Try cross tenant')
