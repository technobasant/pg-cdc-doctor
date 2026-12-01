CREATE ROLE rds_superuser;
CREATE FUNCTION aurora_version() RETURNS text LANGUAGE sql AS $$ SELECT '13.3.1'::text $$;
CREATE TABLE t (id int PRIMARY KEY);
