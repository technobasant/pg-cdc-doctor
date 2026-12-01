SELECT pg_create_logical_replication_slot('cdc_slot', 'pgoutput');
ALTER SYSTEM SET sync_replication_slots = on;
SELECT pg_reload_conf();
SELECT pg_sleep(3);
