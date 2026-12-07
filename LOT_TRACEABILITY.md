
# Lot identity, physical observations, expiry review and recall — 2026-12-05

This release adds a tenant-scoped lot master register, dated expiry advisories,
latest operator-observed bin quantities and append-only lot event history.
Supervisors may recall or restore a lot with a mandatory reason.
New outbound pick plans conservatively reject a bin/SKU when a positive recorded
observation identifies a recalled lot in that bin.

## Operational safeguards and known boundaries

- **Not an authoritative lot ledger.** Observations annotate existing bin stock;
  they do NOT post receipts, convert quantities, transfer or dispatch inventory.
- **No full FEFO enforcement.** Pickers cannot yet choose exact lots for picks;
  absent or stale observations may miss recalled or expired stock.
- **Expiry is advisory.** Expired lots are surfaced as alerts but not universally
  blocked across old fulfillment paths. Quality-hold quarantine is not part of
  this codebase yet, so expired stock must be withheld operationally.
- The recall guard covers **new outbound plans** in bins with positive observed
  recalled units, not legacy transfers, adjustments, relocations, cycle counts,
  existing queued picks or external fulfillment.
- Observation totals may not exceed current physical `BinStock.on_hand` at write
  time. Existing observations can later grow stale if bin quantities change;
  reconcile frequently and never treat them as certified genealogy.
- A lot may have no expiration date; these are flagged `unknown`, not safe.
- A recall record is an operational warning, **not** an automatic product recall
  notification or regulatory compliance implementation.

## Deployment checklist

1. Confirm all earlier migrations (through `20261116_operations_readiness.sql`)
   have run successfully on a disposable PostgreSQL staging database.
2. Back up production data and rehearse restoring that backup.
3. Apply `migrations/20261205_lot_traceability.sql` to staging, then run tests
   with `ELVERIQ_TEST_POSTGRES_URL` where supported.
4. Verify role-based access, multi-warehouse isolation, migrations, and the new
   dashboard on staging before making any production changes.
5. Run `python -m pytest -q` and `node --check dispatchforge_app/static/lots.js`.
6. Verify site TLS certificates and all deployment health checks.
7. Do not describe this as end-to-end traceability or recall compliance until
   scan-to-lot binding is enforced in every stock mutation.

## Example workflow

Register a lot for an existing SKU, record observed quantities at the correct
warehouse bins, review expiration risk, and recall a suspect lot. New picks
from bins with observed recalled units will be refused. After inspection,
a supervisor can restore the lot with an audit reason.
