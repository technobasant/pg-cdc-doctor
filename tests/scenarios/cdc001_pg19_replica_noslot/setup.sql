CREATE TABLE t (id int PRIMARY KEY);
CREATE PUBLICATION pgcdc_pub FOR TABLE t;
-- Another scenario on this server may have dropped its last logical slot a moment ago, and
-- PostgreSQL 19 switches logical decoding off asynchronously: wait until effective_wal_level has
-- fallen back to replica, so this scenario starts from "no logical slot".
DO $$
BEGIN
  FOR i IN 1..100 LOOP
    EXIT WHEN current_setting('effective_wal_level') = 'replica';
    PERFORM pg_sleep(0.1);
  END LOOP;
  IF current_setting('effective_wal_level') <> 'replica' THEN
    RAISE EXCEPTION 'effective_wal_level is still %', current_setting('effective_wal_level');
  END IF;
END $$;
