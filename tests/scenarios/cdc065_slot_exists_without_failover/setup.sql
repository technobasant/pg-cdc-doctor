CREATE TABLE customers (id bigint PRIMARY KEY, email text NOT NULL, created_at timestamptz DEFAULT now());
CREATE TABLE orders (id bigint PRIMARY KEY, customer_id bigint REFERENCES customers (id), total numeric(12,2), status text);
CREATE TABLE order_items (order_id bigint NOT NULL, line int NOT NULL, sku text, qty int, PRIMARY KEY (order_id, line));
CREATE PUBLICATION dbz_pub FOR TABLE customers, orders, order_items;
ALTER SYSTEM SET synchronized_standby_slots = 'pgcdc_standby';
SELECT pg_reload_conf();
SELECT pg_create_logical_replication_slot('dbz_slot', 'pgoutput');
