"""PostgreSQL shadow posting contract."""
from .errors import DomainError


def validate_delta(kind, units):
    directions = {'receive': 1, 'issue': -1, 'adjust': 0}
    if (kind not in directions or type(units) is not int or not 0 < abs(units) <= 1_000_000
            or directions[kind] * units < 0):
        raise DomainError('Invalid posting direction or quantity')


def validate_transition(before, after):
    if (before, after) not in {('reserved', 'fulfilled'), ('reserved', 'canceled')}:
        raise DomainError('Invalid order transition', 409)


def journal_enabled(session):
    from sqlalchemy import text
    return (session.get_bind().dialect.name == 'postgresql' and
            session.scalar(text("SELECT to_regclass('posting_commands') IS NOT NULL")))


def posting(function):
    """Bind SQL row triggers to the outermost command, including nested PO receipts."""
    import hashlib
    import json
    from functools import wraps
    from inspect import signature
    from uuid import uuid4
    from sqlalchemy import text

    contract = signature(function)

    @wraps(function)
    def execute(*args, **kwargs):
        bound = contract.bind(*args, **kwargs)
        bound.apply_defaults()
        data = dict(bound.arguments)
        db = data.pop('session')
        if db.info.get('posting'):
            return function(*args, **kwargs)
        if not journal_enabled(db):
            if (db.get_bind().dialect.name == 'postgresql' and
                    function.__name__ in ('apply_stock_delta', 'receive_purchase_line') and
                    data.get('idempotency_key') is not None):
                raise DomainError('Keyed receipts and adjustments require the posting migration', 503)
            return function(*args, **kwargs)
        op = function.__name__
        bid = data.get('bid', data.get('business_id'))
        actor = data.get('actor_id', data.get('user_id'))
        key = next((data[k] for k in ('key', 'idempotency_key', 'retry_key') if k in data), None)
        digest = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()
        params = dict(b=bid, actor=actor, op=op, k=key, digest=digest, id=str(uuid4()))
        if key is not None and (not isinstance(key, str) or not key.strip() or len(key)>128):
            raise DomainError('Invalid posting key')
        if key:
            db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))'),
                       {'scope': f'{bid}/{op}/{key}'})
            previous = db.scalar(text('''SELECT fingerprint FROM posting_commands
                WHERE business_id=:b AND operation=:op AND request_key=:k'''), params)
            if previous and previous != digest:
                raise DomainError('Posting key reused with changed input', 409)
            if previous and op in ('apply_stock_delta', 'receive_purchase_line'):
                if data.get('kind') == 'adjust':
                    require_owner(db, bid, actor)
                from types import SimpleNamespace
                snapshot = db.scalar(text('''SELECT metadata FROM posting_commands
                    WHERE business_id=:b AND operation=:op AND request_key=:k'''), params)
                return SimpleNamespace(**snapshot['response'])
            # Existing workflow replay paths recheck permissions and reconstruct responses.
        db.flush()
        db.info['posting'] = params
        try:
            db.execute(text("SELECT set_config('elveriq.command',:id,true)"), params)
            result = function(*args, **kwargs)
            db.flush()
            row = result[0] if isinstance(result, tuple) else result
            refs = {k: v for k, v in data.items() if k.endswith('_id') or
                    k in ('kind', 'action', 'reason', 'note', 'accepted', 'damaged')}
            refs['result_id'] = getattr(row, 'id', None)
            if op == 'apply_stock_delta':
                refs['response'] = dict(on_hand=row.on_hand, reserved=row.reserved)
            if op == 'receive_purchase_line':
                refs['response'] = dict(id=row.id, status=row.status)
            if op in ('post_count', 'post_bin_count'):
                refs.update(reason=row.note or 'Physical count', variance=row.counted_on_hand-row.expected_on_hand)
            refs.update(params.pop('links', {}))
            params['meta'] = json.dumps(refs, default=str)
            db.execute(text('''INSERT INTO posting_commands
                (business_id,id,operation,actor_id,request_key,fingerprint,metadata)
                SELECT :b,CAST(:id AS uuid),:op,:actor,:k,:digest,CAST(:meta AS jsonb)
                WHERE EXISTS (SELECT FROM inventory_postings
                              WHERE business_id=:b AND command_id=CAST(:id AS uuid))'''), params)
        except DomainError:
            db.execute(text("SELECT set_config('elveriq.command','',true)"))
            raise
        finally:
            db.info.pop('posting', None)
        db.execute(text("SELECT set_config('elveriq.command','',true)"))
        return result

    return execute


def require_owner(session, bid, actor):
    from sqlalchemy import select
    from .models import User
    if not session.scalar(select(User.id).where(User.business_id == bid,
                                               User.id == actor, User.role == 'owner')):
        raise DomainError('Inventory correction requires an owner', 403)


def history(db, bid, before=None, limit=50, warehouse=None, sku=None):
    from sqlalchemy import text
    if not journal_enabled(db):
        raise DomainError('PostgreSQL journal is not installed', 503)
    filters = 'j.business_id=:b'
    params = dict(b=bid, n=limit+1)
    if warehouse is not None:
        filters += ' AND j.warehouse_id=:w'
        params['w'] = warehouse
    if sku:
        filters += ' AND p.sku=:sku'
        params['sku'] = sku.strip().upper()
    join = ' JOIN products p ON p.business_id=j.business_id AND p.id=j.product_id '
    count = db.scalar(text('SELECT count(*) FROM posting_variance j' + join +
                           'WHERE discrepancy IS NOT NULL AND ' + filters), params)
    if before:
        filters += ' AND j.id<:cursor'
        params['cursor'] = before
    rows = db.execute(text("""SELECT j.id,c.operation,c.actor_id,c.recorded_at,
        c.metadata->>'result_id' AS source_id,j.warehouse_id,p.sku,j.bin_id,
        physical_after-physical_before AS physical,committed_after-committed_before AS committed,
        held_delta FROM inventory_postings j JOIN posting_commands c
        ON c.business_id=j.business_id AND c.id=j.command_id""" + join +
        'WHERE ' + filters + ' ORDER BY j.id DESC LIMIT :n'), params).mappings().all()
    return dict(discrepancies=count, items=[dict(r) for r in rows[:limit]],
                before=rows[limit-1]['id'] if len(rows)>limit else None)
