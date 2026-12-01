CREATE TABLE customers (id bigint PRIMARY KEY, email text NOT NULL, created_at timestamptz DEFAULT now());
CREATE TABLE orders (id bigint PRIMARY KEY, customer_id bigint REFERENCES customers (id), total numeric(12,2), status text);
CREATE TABLE order_items (order_id bigint NOT NULL, line int NOT NULL, sku text, qty int, PRIMARY KEY (order_id, line));
CREATE ROLE dbz_role LOGIN PASSWORD 'pw';
GRANT CREATE ON DATABASE sc_cdc062_all_tables_not_superuser TO dbz_role;
