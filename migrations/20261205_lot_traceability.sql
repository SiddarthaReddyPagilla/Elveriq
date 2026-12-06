
-- Apply only after earlier schema migrations have been verified on staging.
-- This release records lot identities and bin observations; it does not rewrite stock accounting.
BEGIN;
CREATE TABLE inventory_lots (
 id BIGSERIAL PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id),
 product_id INTEGER NOT NULL REFERENCES products(id), lot_code VARCHAR(80) NOT NULL,
 manufacturer VARCHAR(120) NOT NULL DEFAULT '', manufactured_on TIMESTAMPTZ,
 expires_on TIMESTAMPTZ, status VARCHAR(16) NOT NULL DEFAULT 'active',
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 CONSTRAINT uq_inventory_lot_identity UNIQUE (business_id,product_id,lot_code),
 CONSTRAINT lot_status_valid CHECK (status IN ('active','recalled'))
);
CREATE INDEX ix_inventory_lots_business_id ON inventory_lots(business_id);
CREATE INDEX ix_inventory_lots_expiry ON inventory_lots(business_id,expires_on);
CREATE TABLE lot_bin_observations (
 id BIGSERIAL PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id),
 warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
 bin_id INTEGER NOT NULL REFERENCES warehouse_bins(id),
 lot_id INTEGER NOT NULL REFERENCES inventory_lots(id),
 quantity INTEGER NOT NULL CHECK (quantity >= 0),
 observed_by INTEGER NOT NULL REFERENCES users(id), observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 CONSTRAINT uq_lot_bin_observation UNIQUE (business_id,lot_id,bin_id)
);
CREATE INDEX ix_lot_bin_observations_business_id ON lot_bin_observations(business_id);
CREATE TABLE inventory_lot_events (
 id BIGSERIAL PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id),
 lot_id INTEGER NOT NULL REFERENCES inventory_lots(id), actor_id INTEGER NOT NULL REFERENCES users(id),
 action VARCHAR(32) NOT NULL, detail VARCHAR(250) NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_inventory_lot_events_business_id ON inventory_lot_events(business_id);
CREATE INDEX ix_inventory_lot_events_lot ON inventory_lot_events(business_id,lot_id,id);
COMMIT;
