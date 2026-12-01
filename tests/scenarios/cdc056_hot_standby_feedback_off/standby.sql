ALTER SYSTEM SET hot_standby_feedback = off;
SELECT pg_reload_conf();
SELECT pg_sleep(3);
