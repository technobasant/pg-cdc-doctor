CREATE TABLE t (id int PRIMARY KEY);
SELECT pg_create_logical_replication_slot('s1', 'pgoutput');
SELECT pg_create_logical_replication_slot('s2', 'pgoutput');
