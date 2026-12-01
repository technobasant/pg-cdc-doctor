CREATE TABLE orders (id int, customer text PRIMARY KEY, amount numeric(10,2) NOT NULL);
CREATE SUBSCRIPTION sub_native CONNECTION 'host={pub_host} port=5432 dbname={db} user=postgres password={super_pw}' PUBLICATION pub_native;
