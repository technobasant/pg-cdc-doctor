SELECT pg_create_logical_replication_slot('cdc025_held', 'pgoutput');

CREATE TABLE xid_burn (n int);
DO $$ BEGIN FOR i IN 1..130000 LOOP BEGIN INSERT INTO xid_burn VALUES (i); EXCEPTION WHEN OTHERS THEN NULL; END; END LOOP; END $$;
