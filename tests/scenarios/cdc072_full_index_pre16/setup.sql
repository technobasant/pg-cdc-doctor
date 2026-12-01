CREATE TABLE orders (id int, customer text, amount numeric(10,2));
INSERT INTO orders SELECT g, 'c' || g, g FROM generate_series(1, 20) g;
ALTER TABLE orders REPLICA IDENTITY FULL;
CREATE PUBLICATION pub_native FOR TABLE orders;
