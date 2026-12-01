SELECT pg_create_logical_replication_slot('cdc024_lost', 'pgoutput');

CREATE TABLE wal_gen (id bigserial PRIMARY KEY, pad text);
INSERT INTO wal_gen (pad) SELECT repeat('x', 200) FROM generate_series(1, 400000);

CHECKPOINT;
CHECKPOINT;
