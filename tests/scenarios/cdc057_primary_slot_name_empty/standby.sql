ALTER SYSTEM SET primary_slot_name = '';
SELECT pg_reload_conf();
SELECT pg_sleep(3);
