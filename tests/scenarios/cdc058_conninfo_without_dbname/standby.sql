ALTER SYSTEM SET primary_conninfo = 'host={primary_host} port=5432 user=postgres password={super_pw}';
SELECT pg_reload_conf();
SELECT pg_sleep(3);
