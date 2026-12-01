CREATE TABLE customers (id bigint PRIMARY KEY, email text NOT NULL);
INSERT INTO customers SELECT g, 'seed' || g FROM generate_series(1, 5) g;
SELECT pg_create_logical_replication_slot('orphan_slot', 'pgoutput');
INSERT INTO customers SELECT g, 'w' || g FROM generate_series(6, 20) g;
