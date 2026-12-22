# Shadow inventory accounting

StockLevel owns on-hand and reserved. BinStock owns placed and allocated.
Each pair satisfies 0 ≤ committed ≤ physical. Unlocated equals warehouse
physical less placed, including staged picks. Never sum bin and warehouse
quantities together. Quality holds restrict saleability without changing
physical stock. Lot observations are advisory and never supply balances.

Accepted PO and notice scans credit on receipt. Damage adds zero.
Task confirmation credits placement or moves between bins. Order creation
reserves, planning allocates, scan removes placement and allocation to stage.
Sealing has no effect. Dispatch releases reservation and issues once on
reserved → fulfilled. Legacy fulfillment is mutually exclusive with active
picks. Cancellation releases only. Transfers post both signs immediately
in one transaction without an in-transit phase. Count approval posts the
signed difference against its checked snapshot. Disposal debits both scopes.

## Release procedure

1. Require green PostgreSQL CI, a trusted HTTPS health check through the
   configured proxy, approved staging, and a tested restore of the current
   backup to an isolated database. Record the baseline SHA and backup ID.
2. On a restored staging copy verify 20261208_quality_holds.sql then
   20261217_quality_events.sql are present. Run the following in psql with
   ON_ERROR_STOP enabled, from the repository root, while writes are paused.
   Test ROLLBACK first. Repeat with COMMIT on the copy and run the gate.

       BEGIN;
       SET LOCAL lock_timeout = '5s';
       \i migrations/20261220_posting.sql
       \i scripts/posting_opening.sql
       ROLLBACK;

3. With POSTING_CHECK_URL set to the target SQLAlchemy PostgreSQL URL,
   run python -m scripts.check_posting before resuming traffic and regularly
   thereafter. Alert on any nonzero exit. Never open twice or manufacture
   historical events. In production follow the same steps only after approval.
4. Smoke test receipt through sealed dispatch in a synthetic tenant. Repeat
   the gate, check error rates, and investigate every unattributed write.
   Pause writers on drift. Roll back application code to the recorded SHA,
   retaining additive tables and triggers. Reconcile writes before resuming.
   Restore only through the approved recovery process with intervening
   transactions accounted for. Authority changes require separate review.

PostgreSQL uses the journal only after installation. SQLite retains legacy
behavior. Send a stable Idempotency-Key on stock receipt, adjustment and
purchase line receipt. Without a key these legacy requests remain distinct.
