CREATE TABLE orders (id int, customer text, amount numeric(10,2));
CREATE SUBSCRIPTION sub_native CONNECTION 'host={pub_host} port=5432 dbname={db} user=postgres password={super_pw}' PUBLICATION pub_native;
