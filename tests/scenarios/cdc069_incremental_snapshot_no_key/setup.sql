CREATE TABLE customers (id bigint PRIMARY KEY, email text NOT NULL, created_at timestamptz DEFAULT now());
CREATE TABLE orders (id bigint PRIMARY KEY, customer_id bigint REFERENCES customers (id), total numeric(12,2), status text);
CREATE TABLE audit_log (at timestamptz, who text, what text);
CREATE TABLE debezium_signal (id varchar(42) PRIMARY KEY, type varchar(32) NOT NULL, data varchar(2048));
CREATE PUBLICATION dbz_pub FOR TABLE customers, orders, audit_log, debezium_signal;
