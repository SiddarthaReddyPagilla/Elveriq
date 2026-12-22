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
