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


@pytest.fixture
def balanced(journal):
    from pathlib import Path
    with journal[1].begin() as conn:
        conn.exec_driver_sql(Path('scripts/posting_opening.sql').read_text())
    yield journal
    with journal[0]() as db:
        assert gaps(db) == 0


def test_late_hold(balanced):
    from tests_web.test_quality_postgres import test_hold_during_pick_confirmation
    test_hold_during_pick_confirmation(balanced)


def test_racing_receipts(balanced):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from dispatchforge_app.inventory_service import apply_stock_delta
    factory, _, (b,u,w,_) = balanced
    ready = Barrier(2)

    def run(_):
        with factory.begin() as db:
            ready.wait(timeout=10)
            return apply_stock_delta(db,b,w,'BOX',2,'receive','',u,
                                     idempotency_key='concurrent').on_hand

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(run, range(2))) == [12,12]


def test_transfer_vs_adjustment(balanced):
    from dispatchforge_app.transfer_service import transfer_stock
    from dispatchforge_app.inventory_service import apply_stock_delta
    from tests_web.test_quality_postgres import blocked_writer
    factory, _, (b,u,w,d) = balanced
    blocked_writer(factory,
        lambda db: transfer_stock(db,b,w,d,'BOX',8,'',u,'concurrent-transfer'),
        lambda db: apply_stock_delta(db,b,w,'BOX',-4,'adjust','damage',u))


def test_failed_command_append(balanced):
    from sqlalchemy.exc import DBAPIError
    from dispatchforge_app.inventory_service import apply_stock_delta
    with pytest.raises(DBAPIError), balanced[0].begin() as db:
        b,u,w,_ = balanced[2]
        db.execute(text("ALTER TABLE posting_commands ADD CHECK(operation <> 'apply_stock_delta')"))
        apply_stock_delta(db,b,w,'BOX',2,'receive','',u)
    with balanced[0]() as db:
        assert db.scalar(text('SELECT sum(on_hand) FROM stock_levels')) == 10


def test_concurrent_asn(balanced):
    from tests_web.test_ops_postgres import test_concurrent_identical_inbound_scan_posts_stock_once_postgres
    test_concurrent_identical_inbound_scan_posts_stock_once_postgres(balanced)
    with balanced[0]() as db:
        assert db.scalar(text("SELECT count(*) FROM posting_commands WHERE operation='scan_receipt'")) == 1


def test_transfer_race_and_rollback(balanced):
    from tests_web.test_transfers_postgres import (
        test_simultaneous_same_key_creates_one_transfer_postgres,
        test_postgres_rolls_back_after_source_debit)
    test_postgres_rolls_back_after_source_debit(balanced)
    test_simultaneous_same_key_creates_one_transfer_postgres(balanced)


def test_release_gate(pg_store):
    from pathlib import Path
    from scripts.check_posting import problems
    with pg_store[1].connect() as conn:
        assert 'inventory_postings' in problems(conn)
        conn.exec_driver_sql(Path('migrations/20261220_posting.sql').read_text())
        assert '1 balance discrepancies' in problems(conn)
        conn.exec_driver_sql(Path('scripts/posting_opening.sql').read_text())
        assert problems(conn) == []
        conn.exec_driver_sql('ALTER TABLE bin_stocks DISABLE TRIGGER journal_bin')
        assert 'journal_bin' in problems(conn)
        conn.rollback()
        assert 'inventory_postings' in problems(conn)


def test_history_requires_authentication(tmp_path):
    from fastapi.testclient import TestClient
    from dispatchforge_app.database import Database
    from dispatchforge_app.settings import Settings
    from dispatchforge_app.web import create_app
    from tests_web.test_warehouse_web import register
    url = f"sqlite:///{tmp_path / 'history.db'}"
    db = Database(url)
    with TestClient(create_app(db, Settings('development','journal-secret',url))) as client:
        assert client.get('/api/inventory/postings').status_code in (401,403)
        register(client)
        assert client.get('/api/inventory/postings').status_code == 503
    db.dispose()


def test_keyed_receipt_requires_migration(pg_store):
    from dispatchforge_app.inventory_service import apply_stock_delta
    factory, _, (b,u,w,_) = pg_store
    with factory.begin() as db:
        with pytest.raises(DomainError) as error:
            apply_stock_delta(db,b,w,'BOX',1,'receive','',u,idempotency_key='retry')
        assert error.value.status == 503


def test_legacy_upgrade(pg_store):
    from pathlib import Path
    from tests_web.test_quality_postgres import test_quality_sql_upgrade_and_immutable_backfill
    from scripts.check_posting import problems
    test_quality_sql_upgrade_and_immutable_backfill(pg_store)
    with pg_store[1].begin() as conn:
        conn.exec_driver_sql(Path('migrations/20261220_posting.sql').read_text())
        conn.exec_driver_sql(Path('scripts/posting_opening.sql').read_text())
        assert conn.scalar(text('SELECT sum(held_delta) FROM inventory_postings')) == 2
        assert problems(conn) == []
