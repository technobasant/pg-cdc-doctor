SELECT pg_create_logical_replication_slot('cdc026_spill', 'test_decoding');

CREATE TABLE wal_gen (id bigserial PRIMARY KEY, pad text);
INSERT INTO wal_gen (pad) SELECT repeat('x', 200) FROM generate_series(1, 800000);
SELECT count(*) FROM pg_logical_slot_get_changes('cdc026_spill', NULL, NULL);
