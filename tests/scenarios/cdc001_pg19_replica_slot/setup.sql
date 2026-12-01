CREATE TABLE t (id int PRIMARY KEY);
CREATE PUBLICATION pgcdc_pub FOR TABLE t;
-- On PostgreSQL 19 the first logical slot switches logical decoding on although wal_level is replica.
SELECT pg_create_logical_replication_slot('cdc_slot', 'pgoutput');
