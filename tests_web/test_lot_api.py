
"""Real authenticated API and cross-workspace lot visibility checks."""
from fastapi.testclient import TestClient
from dispatchforge_app.database import Database
from dispatchforge_app.settings import Settings
from dispatchforge_app.web import create_app
from tests_web.test_warehouse_web import register
from sqlalchemy import select
from dispatchforge_app.models import User,WarehouseBin,BinStock,StockLevel,Product


def test_lot_api_auth_roles_and_ledger_isolation(tmp_path):
    url=f"sqlite:///{tmp_path/'lot.sqlite3'}"
    db=Database(url)
    with TestClient(create_app(db,Settings('development','lot-test-secret',url))) as c:
        headers=register(c)
        wid=c.get('/api/warehouses').json()[0]['id']
        with db.SessionLocal() as s:
            user=s.scalar(select(User).where(User.email=='owner@example.com'))
            product=s.scalar(select(Product).where(Product.business_id==user.business_id))
            if product is None:
                product=Product(business_id=user.business_id,sku='LOT-SKU',name='Lot sample');s.add(product);s.flush()
            else:product.sku='LOT-SKU'
            bin_row=WarehouseBin(business_id=user.business_id,warehouse_id=wid,code='LOT-A');s.add(bin_row);s.flush()
            stock=BinStock(business_id=user.business_id,warehouse_id=wid,bin_id=bin_row.id,product_id=product.id,on_hand=8,allocated=0)
            s.add(stock)
            if not s.scalar(select(StockLevel).where(StockLevel.warehouse_id==wid,StockLevel.product_id==product.id)):
                s.add(StockLevel(business_id=user.business_id,warehouse_id=wid,product_id=product.id,on_hand=8,reserved=0))
            s.commit();bin_id=bin_row.id
        assert c.post('/api/lots',json={'sku':'LOT-SKU','lot_code':'A1'}).status_code in (401,403)
        result=c.post('/api/lots',headers=headers,json={'sku':'LOT-SKU','lot_code':'A1'})
        assert result.status_code==200,result.text
        lid=result.json()['id']
        assert c.post(f'/api/lots/{lid}/observations',headers=headers,json={'warehouse_id':wid,'bin_id':bin_id,'quantity':5}).status_code==200
        assert len(c.get(f'/api/lots/{lid}/observations').json())==1
        assert c.post(f'/api/lots/{lid}/recall',headers=headers,json={'reason':'Supplier requested immediate recall'}).status_code==200
        assert c.get('/api/lots-expiry/metrics').json()['recalled']==1
        assert c.post(f'/api/lots/{lid}/restore',headers=headers,json={'reason':'Validated sample and release authorized'}).status_code==200
        assert c.get(f'/api/lots/{lid}/events').status_code==200
        register(c,'Different business','lot-isolation@example.com')
        assert c.get('/api/lots').json()==[]
        assert c.get(f'/api/lots/{lid}').status_code==404
    db.dispose()
