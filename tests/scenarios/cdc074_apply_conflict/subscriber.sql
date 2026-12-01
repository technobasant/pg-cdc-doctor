CREATE TABLE orders (id int PRIMARY KEY, customer text NOT NULL, amount numeric(10,2) NOT NULL);
CREATE SUBSCRIPTION sub_native CONNECTION 'host={pub_host} port=5432 dbname={db} user=postgres password={super_pw}' PUBLICATION pub_native WITH (copy_data = false);
