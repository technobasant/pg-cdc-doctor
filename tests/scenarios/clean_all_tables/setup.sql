CREATE TABLE accounts (id bigint PRIMARY KEY, name text);
CREATE TABLE ledger (id bigint PRIMARY KEY, account_id bigint, amount numeric);
CREATE TABLE events (id bigint, created date NOT NULL, payload int, PRIMARY KEY (id, created)) PARTITION BY RANGE (created);
CREATE TABLE events_2026_01 PARTITION OF events FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');
CREATE TABLE events_2026_02 PARTITION OF events FOR VALUES FROM ('2026-02-01') TO ('2026-03-01');
CREATE PUBLICATION all_pub FOR ALL TABLES WITH (publish_via_partition_root = true);
