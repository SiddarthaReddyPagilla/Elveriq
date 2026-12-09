-- Quality holds (quarantine) for physical bin/SKU stock.
-- Additive only: creates one table and indexes; existing rows are untouched.
-- Apply after 20261205_lot_traceability.sql has been verified on staging.
-- Rollback (only safe before any hold is recorded): DROP TABLE quality_holds;
BEGIN;
CREATE TABLE quality_holds (
 id BIGSERIAL PRIMARY KEY,
 business_id INTEGER NOT NULL REFERENCES businesses(id),
 warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
 bin_id INTEGER NOT NULL REFERENCES warehouse_bins(id),
 product_id INTEGER NOT NULL REFERENCES products(id),
 quantity INTEGER NOT NULL,
 reason VARCHAR(250) NOT NULL,
 status VARCHAR(16) NOT NULL DEFAULT 'active',
 idempotency_key VARCHAR(128) NOT NULL,
 request_fingerprint VARCHAR(64) NOT NULL,
 created_by INTEGER NOT NULL REFERENCES users(id),
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 released_by INTEGER REFERENCES users(id),
 released_at TIMESTAMPTZ,
 release_reason VARCHAR(250) NOT NULL DEFAULT '',
 CONSTRAINT uq_quality_hold_key UNIQUE (business_id, idempotency_key),
 CONSTRAINT quality_hold_qty_positive CHECK (quantity > 0),
 CONSTRAINT quality_hold_status_valid CHECK (status IN ('active','released')),
 CONSTRAINT quality_hold_release_consistent CHECK (
   (status = 'active' AND released_at IS NULL AND released_by IS NULL) OR
   (status = 'released' AND released_at IS NOT NULL AND released_by IS NOT NULL))
);
CREATE INDEX ix_quality_holds_business_id ON quality_holds(business_id);
CREATE INDEX ix_quality_holds_bin_sku ON quality_holds(business_id, bin_id, product_id, status);
COMMIT;
