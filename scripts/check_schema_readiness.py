"""Read-only preflight for warehouse execution schema (never runs migrations)."""
import sys
from sqlalchemy import create_engine, inspect, text, CheckConstraint, UniqueConstraint
from sqlalchemy.exc import SQLAlchemyError
from dispatchforge_app.models import Base
from dispatchforge_app.settings import load_settings

# Key tables introduced by the warehouse execution, inbound and ops releases.
REQUIRED_TABLES = (
    'businesses', 'users', 'products', 'warehouses', 'stock_levels', 'quality_hold_events',
    'warehouse_bins', 'bin_stocks', 'warehouse_tasks', 'warehouse_task_events',
    'bin_cycle_counts', 'outbound_picks', 'outbound_pick_events',
    'outbound_cartons', 'outbound_carton_items', 'outbound_shipments',
    'inbound_notices', 'inbound_notice_lines', 'inbound_receipts',
    'inbound_notice_events', 'warehouse_exceptions',
    'warehouse_exception_events', 'shipment_tracking_updates',
    # Lot traceability (20261205) and quality holds (20261208): stock-safety
    # guards query these tables on every pick, move, transfer and reservation.
    'inventory_lots', 'lot_bin_observations', 'inventory_lot_events', 'quality_holds',
)


def schema_gaps(engine):
    """Return missing tables/columns without modifying the target database."""
    inspector = inspect(engine)
    existing = set(inspector.get_table_names())
    missing_tables = sorted(set(REQUIRED_TABLES) - existing)
    missing_columns = {}
    for name in REQUIRED_TABLES:
        if name not in existing:
            continue
        actual = {col['name'] for col in inspector.get_columns(name)}
        required = set(Base.metadata.tables[name].columns.keys())
        absent = sorted(required - actual)
        if absent:
            missing_columns[name] = absent
    return missing_tables, missing_columns


def quality_gaps(engine):
    inspector = inspect(engine)
    errors = []
    existing = set(inspector.get_table_names())
    for name in ('quality_holds', 'quality_hold_events'):
        if name not in existing:
            errors.append(name)
            continue
        table = Base.metadata.tables[name]
        indexes = {i['name']: i['column_names'] for i in inspector.get_indexes(name)}
        for index in table.indexes:
            if indexes.get(index.name) != list(index.columns.keys()):
                errors.append(index.name)
        checks = {c['name'] for c in inspector.get_check_constraints(name)}
        unique = {c['name']: c['column_names'] for c in inspector.get_unique_constraints(name)}
        for constraint in table.constraints:
            if isinstance(constraint, CheckConstraint) and constraint.name not in checks:
                errors.append(constraint.name)
            if isinstance(constraint, UniqueConstraint) and unique.get(
                    constraint.name) != list(constraint.columns.keys()):
                errors.append(constraint.name)
        targets = {(tuple(f['constrained_columns']), f['referred_table'],
                    tuple(f['referred_columns'])) for f in inspector.get_foreign_keys(name)}
        for fk in table.foreign_keys:
            if ((fk.parent.name,), fk.column.table.name, (fk.column.name,)) not in targets:
                errors.append(f'{name}.{fk.parent.name} foreign key')
    if engine.dialect.name == 'postgresql' and 'quality_hold_events' in existing:
        with engine.connect() as conn:
            if not conn.scalar(text('''SELECT EXISTS (SELECT 1 FROM pg_trigger
                    WHERE tgrelid = 'quality_hold_events'::regclass
                      AND tgname = 'preserve_quality_history' AND tgenabled IN ('O','A')
                      AND (tgtype::int & 58) = 58)''')):
                errors.append('preserve_quality_history')
    return sorted(errors)


def main():
    engine = None
    try:
        settings = load_settings()
        engine = create_engine(settings.database_url, pool_pre_ping=True)
        missing_tables, missing_columns = schema_gaps(engine)
        quality_errors = quality_gaps(engine)
    except (SQLAlchemyError, RuntimeError, ValueError) as exc:
        print(f'Schema preflight could not complete: {type(exc).__name__}', file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()
    print('Warehouse schema preflight (read-only)')
    if missing_tables:
        print('Missing tables:', ', '.join(missing_tables))
    for name, columns in sorted(missing_columns.items()):
        print(f'Missing columns in {name}: {", ".join(columns)}')
    if quality_errors:
        print('Quality schema gaps:', ', '.join(quality_errors))
    if missing_tables or missing_columns or quality_errors:
        print('NOT READY: apply reviewed migrations to staging before release.')
        return 2
    print(f'PASS: {len(REQUIRED_TABLES)} warehouse tables and required columns present.')
    print('Note: this is not a data-integrity, concurrency or migration-history audit.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
