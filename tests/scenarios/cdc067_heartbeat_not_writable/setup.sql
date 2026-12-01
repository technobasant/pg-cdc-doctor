CREATE TABLE customers (id bigint PRIMARY KEY, email text NOT NULL, created_at timestamptz DEFAULT now());
CREATE TABLE orders (id bigint PRIMARY KEY, customer_id bigint REFERENCES customers (id), total numeric(12,2), status text);
CREATE TABLE dbz_heartbeat (id int PRIMARY KEY, ts timestamptz);
CREATE PUBLICATION dbz_pub FOR TABLE customers, orders;
CREATE ROLE dbz_hb LOGIN PASSWORD 'x';
GRANT SELECT ON dbz_heartbeat TO dbz_hb;
