-- Execute only as part of initial installation, before admitting writers.
LOCK TABLE stock_levels,bin_stocks,quality_holds IN SHARE MODE;
DO $$ BEGIN
    IF EXISTS (SELECT FROM posting_commands) THEN
        RAISE EXCEPTION 'Opening import requires an empty journal';
    END IF;
END $$;
WITH opening AS (
    INSERT INTO posting_commands(business_id,id,operation)
    SELECT id,gen_random_uuid(),'opening_import' FROM businesses
    RETURNING business_id,id
)
INSERT INTO inventory_postings(business_id,command_id,warehouse_id,product_id,bin_id,
    physical_before,physical_after,committed_before,committed_after,held_delta)
SELECT business_id,id,warehouse_id,product_id,nullif(location,0),0,physical,0,committed,held
FROM posting_live JOIN opening USING(business_id);
