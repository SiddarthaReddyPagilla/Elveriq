"""Read-only PostgreSQL shadow gate. Exit nonzero on missing protections or any drift."""
import os
from sqlalchemy import create_engine, inspect, text


def problems(conn):
    inspector = inspect(conn)
    missing = {'posting_commands', 'inventory_postings'} - set(inspector.get_table_names())
    missing.update({'posting_live', 'posting_variance'} - set(inspector.get_view_names()))
    if missing:
        return sorted(missing)
    errors = []
    keys = inspector.get_unique_constraints('posting_commands')
    if not any(k['column_names'] == ['business_id', 'operation', 'request_key'] for k in keys):
        errors.append('request uniqueness')
    for table, targets in [('posting_commands', {'users', 'businesses'}),
                           ('inventory_postings', {'products','warehouses','warehouse_bins','posting_commands'})]:
        actual = {fk['referred_table'] for fk in inspector.get_foreign_keys(table)
                  if fk['constrained_columns'][0] == 'business_id'}
        errors.extend(sorted(targets-actual))
    triggers = set(conn.execute(text("""SELECT c.relname,t.tgname FROM pg_trigger t
        JOIN pg_class c ON c.oid=t.tgrelid WHERE c.relnamespace=current_schema()::regnamespace
        AND t.tgenabled IN ('O','A')""")).all())
    for pair in [('stock_levels','journal_stock'), ('bin_stocks','journal_bin'),
                 ('quality_holds','journal_hold'), ('posting_commands','immutable_command'),
                 ('inventory_postings','immutable_posting')]:
        if pair not in triggers:
            errors.append(pair[1])
    bad = conn.scalar(text('SELECT count(*) FROM posting_variance WHERE discrepancy IS NOT NULL'))
    if bad:
        errors.append(f'{bad} balance discrepancies')
    if conn.scalar(text("SELECT EXISTS(SELECT FROM posting_commands WHERE operation='unattributed')")):
        errors.append('unattributed writes')
    return errors


if __name__ == '__main__':
    with create_engine(os.environ['POSTING_CHECK_URL']).begin() as connection:
        connection.execute(text('SET TRANSACTION READ ONLY'))
        failures = problems(connection)
        for failure in failures:
            print(failure)
        raise SystemExit(int(bool(failures)))
