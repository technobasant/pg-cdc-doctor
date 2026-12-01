CREATE TABLE orders (id serial PRIMARY KEY, customer text NOT NULL);
INSERT INTO orders (customer) SELECT 'c' || g FROM generate_series(1, 50) g;
CREATE PUBLICATION pub_native FOR ALL TABLES, ALL SEQUENCES;
