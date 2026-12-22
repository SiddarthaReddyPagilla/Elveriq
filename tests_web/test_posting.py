import pytest
from sqlalchemy import text
from dispatchforge_app.errors import DomainError
from dispatchforge_app.posting import validate_delta, validate_transition
from tests_web.test_transfers_postgres import pg_store


def test_contract():
    validate_delta('issue', -1)
    validate_transition('reserved', 'fulfilled')
    for args in [('receive', -1), ('issue', True), ('adjust', 0), ('fake', 1)]:
        with pytest.raises(DomainError):
            validate_delta(*args)
    with pytest.raises(DomainError):
        validate_transition('fulfilled', 'reserved')


@pytest.fixture
def journal(pg_store):
    from pathlib import Path
    with pg_store[1].begin() as conn:
        conn.exec_driver_sql(Path('migrations/20261220_posting.sql').read_text())
    return pg_store


def test_protected_journal(journal):
    from sqlalchemy.exc import DBAPIError
    factory, _, (bid, uid, *_)=journal
    for sql in ['DELETE FROM inventory_postings', 'UPDATE posting_commands SET operation=null',
                "INSERT INTO posting_commands(business_id,id,operation,actor_id) VALUES (:b,gen_random_uuid(),'bad',-1)"]:
        with pytest.raises(DBAPIError), factory.begin() as db:
            db.execute(text(sql), {'b': bid})


def test_capture_and_rollback(journal):
    factory, _, _ = journal
    with factory.begin() as db:
        db.execute(text('UPDATE stock_levels SET reserved=2 WHERE on_hand=10'))
        assert db.scalar(text('SELECT committed_after FROM inventory_postings')) == 2
        db.rollback()
    with factory() as db:
        assert not db.scalar(text('SELECT count(*) FROM inventory_postings'))


def test_key_conflict(journal):
    from dispatchforge_app.posting import posting

    @posting
    def reserve(session, bid, actor_id, key, qty):
        session.execute(text('UPDATE stock_levels SET reserved=:q WHERE on_hand=10'), {'q': qty})

    factory, _, (bid, uid, *_)=journal
    with factory.begin() as db:
        reserve(db, bid, uid, 'same', 1)
        with pytest.raises(DomainError):
            reserve(db, bid, uid, 'same', 2)
        assert db.scalar(text('SELECT count(*) FROM posting_commands')) == 1


def gaps(db):
    return db.scalar(text('SELECT count(*) FROM posting_variance WHERE discrepancy IS NOT NULL'))


def test_opening(journal):
    from pathlib import Path
    with journal[0].begin() as db:
        assert gaps(db) == 1
        db.connection().exec_driver_sql(Path('scripts/posting_opening.sql').read_text())
        assert gaps(db) == 0
        db.execute(text('UPDATE stock_levels SET on_hand=12 WHERE on_hand=10'))
        assert gaps(db) == 0
        db.execute(text('ALTER TABLE stock_levels DISABLE TRIGGER journal_stock'))
        db.execute(text('UPDATE stock_levels SET on_hand=11 WHERE on_hand=12'))
        assert gaps(db) == 1


def test_receive_replay(journal):
    from dispatchforge_app.inventory_service import apply_stock_delta
    factory, _, (bid, uid, wid, _)=journal
    with factory.begin() as db:
        for _ in range(2):
            assert apply_stock_delta(db,bid,wid,'BOX',4,'receive','ok',uid,
                                     idempotency_key='receipt1').on_hand == 14
        with pytest.raises(DomainError):
            apply_stock_delta(db,bid,wid,'BOX',5,'receive','ok',uid,idempotency_key='receipt1')
        assert db.scalar(text('SELECT physical_after FROM inventory_postings')) == 14


def test_putaway_scope(journal):
    from tests_web.test_outbound_postgres import prepare
    factory, *_ = prepare(journal)
    with factory() as db:
        assert db.execute(text("""SELECT physical_after,metadata->>'task_id'
            FROM inventory_postings JOIN posting_commands c ON c.id=command_id
            WHERE operation='complete_task' AND bin_id IS NOT NULL""")).one() == (10,'1')


def test_pick_scope(journal):
    from tests_web.test_outbound_postgres import prepare
    from dispatchforge_app.outbound_service import plan_pick, claim_pick, start_pick, scan_pick
    factory,b,u,w,loc,order,line = prepare(journal)
    with factory.begin() as db:
        pick,_ = plan_pick(db,b,order,line,loc,8,u,'posting-pick-01')
        claim_pick(db,b,pick.id,u)
        start_pick(db,b,pick.id,u)
        for replay in (False,True):
            assert scan_pick(db,b,pick.id,u,'BOX','PG-PICK')[1] == replay
        assert db.execute(text("""SELECT physical_after,committed_after FROM inventory_postings
            JOIN posting_commands c ON c.id=command_id WHERE operation='scan_pick'""")).one() == (2,0)


def test_issue_links(journal):
    from tests_web.test_outbound_postgres import test_concurrent_duplicate_dispatch_goods_issues_once_postgres
    test_concurrent_duplicate_dispatch_goods_issues_once_postgres(journal)
    with journal[0]() as db:
        assert db.execute(text("""SELECT physical_after-physical_before,
            metadata->'carton_ids', metadata->'shipment_id'
            FROM inventory_postings JOIN posting_commands c ON c.id=command_id
            WHERE operation='dispatch_order'""")).one() == (-8,[1],1)


def test_paired_transfer(journal):
    from dispatchforge_app.transfer_service import transfer_stock
    factory, _, (b,u,w,d) = journal
    with factory.begin() as db:
        for replay in (False, True):
            assert transfer_stock(db,b,w,d,'BOX',3,'',u,'post-transfer-01')[1] == replay
        assert db.execute(text("""SELECT count(*),sum(physical_after-physical_before),
            count(DISTINCT command_id) FROM inventory_postings""")).one() == (2,0,1)


def test_correction_reason_and_actor(journal):
    from dispatchforge_app.inventory_service import apply_stock_delta
    from dispatchforge_app.cycle_count_service import start_count, post_count
    factory, _, (b,u,w,_) = journal
    with factory.begin() as db:
        for note, actor in [('',u), ('damage',-1)]:
            with pytest.raises(DomainError):
                apply_stock_delta(db,b,w,'BOX',-1,'adjust',note,actor)
        count = start_count(db,b,w,'BOX',u,'Recheck')
        post_count(db,b,count.id,9,u)
        assert db.scalar(text("SELECT metadata->'variance' FROM posting_commands")) == -1


def test_history(journal):
    from dispatchforge_app.posting import history
    factory, _, (b,u,w,_) = journal
    with factory.begin() as db:
        db.execute(text('UPDATE stock_levels SET on_hand=on_hand+1'))
        first = history(db,b,limit=1)
        assert history(db,b,first['before'])['items'][0]['id'] < first['before']
        assert not history(db,b+1)['items']
        assert len(history(db,b,warehouse=w,sku='box')['items']) == 1
