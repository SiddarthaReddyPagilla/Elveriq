# Stock safety: quality holds and restriction-aware availability (December 2026)

## What changed

| Area | Behaviour |
| --- | --- |
| Quality holds | `POST /api/quality/holds` (owner/manager, `Idempotency-Key` required) quarantines units of a SKU in one bin. `.../release` (owner/manager) and `.../dispose` (owner only) close a hold with an audited reason. Holds never post stock; disposal writes off units with a `quality_disposal` movement. |
| Shared availability | `dispatchforge_app/stock_safety.py` is the single definition. Per bin: a lot-restricted bin/SKU (observed recalled or expired lot) blocks **all** its units; otherwise active hold units are blocked. Restrictions are never double-counted. `available_to_promise = on_hand - reserved - blocked`. |
| Orders | Reservations require available-to-promise. |
| Moves / unlocates / picks | Creation requires free bin units; scan completion re-checks holds and lot restrictions inside the same atomic `UPDATE`, so a hold, recall or expiry recorded after planning stops the movement. Cancel releases the reservation. |
| Transfers | Still limited to free unlocated stock, and must leave enough unrestricted units to cover open reservations. Move/unlocate guards close the path by which restricted bin stock could reach the transferable pool. |
| Adjustments / counts | Negative adjustments and downward warehouse counts keep reservation coverage. Bin counts cannot fall below held units (dispose or release the hold first). Owner bin counts remain the correction path for recalled bins. |
| Visibility | `GET /api/inventory/availability`, `quality_held` / `lot_restricted` on `/api/locations/stock`, restriction-aware `available` in `/api/inventory` and replenishment, and a read-only *Stock safety* panel in the Lots view. |

## Concurrency

Every restriction-aware writer locks the warehouse/SKU `stock_levels` row **before** its guarded `UPDATE`. Under PostgreSQL READ COMMITTED, an `UPDATE` that waits on a row lock re-checks only that row; correlated subqueries (holds, lot observations) keep the statement's original snapshot. Locking first in a separate statement guarantees the guard sees holds or recalls committed while it waited. `tests_web/test_stock_safety_postgres.py` reproduces the race for orders and adjustments.

## Migration and rollout

1. Back up production and confirm `20261205_lot_traceability.sql` is applied.
2. On staging: `psql -v ON_ERROR_STOP=1 -f migrations/20261208_quality_holds.sql` (additive: one table, two indexes).
3. Run `python scripts/check_schema_readiness.py` (now also requires lot and quality-hold tables) and the PostgreSQL suite:
   `ELVERIQ_TEST_POSTGRES_URL=postgresql+psycopg://... python -m pytest -q tests_web/*postgres*`
4. Deploy application code only after the migration, because guards query `quality_holds`.
5. Rollback before any hold is recorded: redeploy the previous release, then `DROP TABLE quality_holds;`. After holds exist, keep the table and roll back code only.

## Known limitations

- Holds are bin/SKU level, not lot level; lot observations are advisory evidence and may be stale or missing. Absence of an observation does not prove a bin is unrestricted.
- One observed recalled/expired lot conservatively locks the whole bin/SKU, including good units of other lots.
- Putting stock **into** a lot-restricted bin is not blocked; it becomes restricted too.
- No dedicated quarantine bin type or move-to-quarantine flow yet: restricted stock stays in place until disposed, counted down by an owner, or released.
- Order fulfillment still debits unlocated stock only, so it is unaffected by bin restrictions by design.
