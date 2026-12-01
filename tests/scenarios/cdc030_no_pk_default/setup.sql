CREATE TABLE no_pk (id int, v text);
CREATE TABLE with_pk (id int PRIMARY KEY, v text);
CREATE PUBLICATION p FOR TABLE no_pk, with_pk;
INSERT INTO no_pk VALUES (1, 'a');
