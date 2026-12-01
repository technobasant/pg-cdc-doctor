CREATE TABLE orders (id int PRIMARY KEY, customer text NOT NULL, amount numeric(10,2) NOT NULL);
INSERT INTO orders SELECT g, 'c' || g, g FROM generate_series(1, 20) g;
CREATE PUBLICATION pub_native FOR TABLE orders (id, customer);
