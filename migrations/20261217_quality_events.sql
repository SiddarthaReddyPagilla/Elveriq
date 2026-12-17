BEGIN;
LOCK TABLE quality_holds IN SHARE ROW EXCLUSIVE MODE;
CREATE TABLE quality_hold_events (
    id BIGSERIAL PRIMARY KEY,
    business_id INTEGER NOT NULL REFERENCES businesses(id),
    hold_id BIGINT NOT NULL REFERENCES quality_holds(id),
    actor_id INTEGER NOT NULL REFERENCES users(id),
    kind VARCHAR(16) NOT NULL CONSTRAINT quality_event_kind CHECK (kind IN ('placed','released','disposed')),
    reason VARCHAR(250) NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    retry_key VARCHAR(128),
    CONSTRAINT uq_quality_event_kind UNIQUE (hold_id, kind)
);
CREATE INDEX ix_quality_event_timeline ON quality_hold_events(business_id, hold_id, id);
INSERT INTO quality_hold_events (business_id, hold_id, actor_id, kind, reason, occurred_at)
SELECT business_id, id, created_by, 'placed', reason, created_at FROM quality_holds;
-- Legacy releases have no structured disposition. Preserve the original reason verbatim.
INSERT INTO quality_hold_events (business_id, hold_id, actor_id, kind, reason, occurred_at)
SELECT business_id, id, released_by, 'released', release_reason, released_at
FROM quality_holds WHERE status = 'released';
CREATE FUNCTION protect_quality_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Quality history is append only';
END;
$$;
CREATE TRIGGER preserve_quality_history BEFORE UPDATE OR DELETE OR TRUNCATE ON quality_hold_events
FOR EACH STATEMENT EXECUTE FUNCTION protect_quality_history();
COMMIT;
