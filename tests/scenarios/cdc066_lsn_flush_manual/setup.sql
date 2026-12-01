CREATE TABLE customers (id bigint PRIMARY KEY, email text NOT NULL, created_at timestamptz DEFAULT now());
CREATE TABLE orders (id bigint PRIMARY KEY, customer_id bigint REFERENCES customers (id), total numeric(12,2), status text);
CREATE PUBLICATION dbz_pub FOR TABLE customers, orders;
