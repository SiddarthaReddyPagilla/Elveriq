# Observed Lot Restrictions — December 7 Release

## Behavior

- New outbound pick plans reject a bin/SKU when a **positive observed** lot quantity is recalled or expired.
- Existing unpicked work is rechecked at scan confirmation inside the conditional bin stock update.
- Risk endpoints `/api/lots-restrictions/summary` and `/api/lots-restrictions/locations` are authenticated and workspace-scoped; their data does not post inventory.
- The Lot Traceability workbench shows the restricted location list and expiry status.
- A corrected recall release removes the recall restriction only if the lot is not also expired.

## Non-goals / release safety

- Observation rows are **not** authoritative lot stock balances; they can become stale when stock moves.
- Missing observations do **not** establish that stock is safe. Unknown expiry is not implicitly blocked.
- Already picked/staged goods, manual adjustments, legacy transfers and fulfillment still require additional controls; the update does not certify FEFO or regulated recall compliance.
- No new database migration. Run full regression suite and PostgreSQL staging concurrency tests before production.

## Verify

```bash
python -m pytest -q test_lot_traceability.py test_lot_restrictions.py
python -m pytest -q
node --check dispatchforge_app/static/lots.js
```
