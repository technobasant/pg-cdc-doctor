CREATE TABLE refs (id int PRIMARY KEY, other_table oid);
CREATE PUBLICATION p FOR TABLE refs;
