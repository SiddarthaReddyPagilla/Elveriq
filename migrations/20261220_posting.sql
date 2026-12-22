CREATE UNIQUE INDEX posting_actor_scope ON users(business_id,id);
CREATE UNIQUE INDEX posting_product_scope ON products(business_id,id);
CREATE UNIQUE INDEX posting_warehouse_scope ON warehouses(business_id,id);
CREATE UNIQUE INDEX posting_bin_scope ON warehouse_bins(business_id,warehouse_id,id);

CREATE TABLE posting_commands (
    business_id integer REFERENCES businesses(id),
    id uuid NOT NULL,
    operation text NOT NULL,
    actor_id integer,
    request_key text,
    fingerprint text,
    metadata jsonb NOT NULL DEFAULT '{}',
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (business_id,id),
    UNIQUE (business_id,operation,request_key),
    FOREIGN KEY (business_id,actor_id) REFERENCES users(business_id,id)
);
CREATE TABLE inventory_postings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    business_id integer NOT NULL,
    command_id uuid NOT NULL,
    warehouse_id integer NOT NULL,
    product_id integer NOT NULL,
    bin_id integer,
    physical_before integer NOT NULL,
    physical_after integer NOT NULL,
    committed_before integer NOT NULL,
    committed_after integer NOT NULL,
    held_delta integer NOT NULL DEFAULT 0,
    CHECK (committed_after BETWEEN 0 AND physical_after),
    FOREIGN KEY (business_id,command_id) REFERENCES posting_commands(business_id,id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (business_id,warehouse_id) REFERENCES warehouses(business_id,id),
    FOREIGN KEY (business_id,product_id) REFERENCES products(business_id,id),
    FOREIGN KEY (business_id,warehouse_id,bin_id) REFERENCES warehouse_bins(business_id,warehouse_id,id)
);
CREATE INDEX posting_history ON inventory_postings(business_id,id DESC);
CREATE INDEX posting_scope ON inventory_postings(business_id,warehouse_id,product_id,bin_id,id);
CREATE INDEX posting_command ON inventory_postings(business_id,command_id);

CREATE FUNCTION reject_posting_edit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Inventory journal is append only';
END $$;
CREATE TRIGGER immutable_command BEFORE UPDATE OR DELETE OR TRUNCATE ON posting_commands
    FOR EACH STATEMENT EXECUTE FUNCTION reject_posting_edit();
CREATE TRIGGER immutable_posting BEFORE UPDATE OR DELETE OR TRUNCATE ON inventory_postings
    FOR EACH STATEMENT EXECUTE FUNCTION reject_posting_edit();
