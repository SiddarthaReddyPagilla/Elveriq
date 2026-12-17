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
| Visibility | `GET /api/inventory/availability`, `quality_held` / `lot_restricted` on `/api/locations/stock`, restriction-aware `available` in `/api/inventory` and replenishment, and a *Stock safety* panel with manager controls in the Lots view. |

## Concurrency

Every restriction-aware writer locks the warehouse/SKU `stock_levels` row **before** its guarded `UPDATE`. Under PostgreSQL READ COMMITTED, an `UPDATE` that waits on a row lock re-checks only that row; correlated subqueries (holds, lot observations) keep the statement's original snapshot. Locking first in a separate statement guarantees the guard sees holds or recalls committed while it waited. `tests_web/test_stock_safety_postgres.py` reproduces the race for orders and adjustments.

## Migration and rollout

1. Verify the target database, freeze stock writers and record a restorable snapshot with a timestamp. Rehearse recovery on an isolated staging copy. Confirm the lot migration from 20261205 and its dependencies are present.
2. On staging, inspect migration history. Apply each missing migration once in order with `psql -X -v ON_ERROR_STOP=1 -f migrations/20261208_quality_holds.sql` followed by `psql -X -v ON_ERROR_STOP=1 -f migrations/20261217_quality_events.sql`. The second migration locks the hold table while backfilling events. Historical disposal reasons remain verbatim under released events. Never rerun the scripts over existing tables.
3. With DATABASE_URL set to staging, run `python -m scripts.check_schema_readiness`. Verify one placement per hold and one terminal event per closed hold, check tenant ownership, and reconcile bin quantities with warehouse stock. Investigate every mismatch before rollout.
4. Set ELVERIQ_TEST_POSTGRES_URL to a separate disposable PostgreSQL database. Run the complete suite and CI with zero skips. Exercise a synthetic manager hold, blocked scan, matching release retry, staff denial, CSV download and successful scan. Verify warehouse and bin balances and history before and after each action.
5. Confirm GitHub main, CI, certificate trust, staging health and backup restore evidence. Coordinate the production migration during a write freeze before enabling the automatic application rollout. Never deploy against a missing event table. Verify /api/health and HTTPS through the public hostname before restoring writes.
6. On failure keep writes frozen. Roll back an uncommitted migration transaction. Preserve both tables after commit and use only an application version that enforces holds and journals changes. If necessary restore the snapshot to an isolated database, reconcile newer movements and obtain approval before switching traffic. Never drop live hold history.

Positive adjustments require an inspection flag and note. Returns require an explicit saleable inspection and findings. Segregate damaged or unknown returns physically pending review. Damaged ASN units stay in receiving history outside saleable stock.

## Known limitations

- Holds are bin/SKU level, not lot level; lot observations are advisory evidence and may be stale or missing. Absence of an observation does not prove a bin is unrestricted.
- One observed recalled/expired lot conservatively locks the whole bin/SKU, including good units of other lots.
- Putaway and relocation reject a destination with an active hold or unsafe observation for that SKU.
- No dedicated quarantine bin type or move-to-quarantine flow yet: restricted stock stays in place until disposed, counted down by an owner, or released.
- Order fulfillment still debits unlocated stock only, so it is unaffected by bin restrictions by design.
