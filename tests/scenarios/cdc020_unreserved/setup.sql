SELECT pg_create_logical_replication_slot('cdc_unreserved', 'pgoutput');

CREATE TABLE wal_gen (id bigserial PRIMARY KEY, pad text);
INSERT INTO wal_gen (pad) SELECT repeat('x', 200) FROM generate_series(1, 400000);

CHECKPOINT;
ALTER SYSTEM SET max_slot_wal_keep_size = '16MB';
SELECT pg_reload_conf();
SELECT pg_sleep(1.5);
