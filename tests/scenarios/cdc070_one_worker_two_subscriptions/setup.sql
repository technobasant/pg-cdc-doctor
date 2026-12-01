CREATE TABLE a (id int PRIMARY KEY, v text);
CREATE TABLE b (id int PRIMARY KEY, v text);
INSERT INTO a SELECT g, 'x' FROM generate_series(1, 20) g;
INSERT INTO b SELECT g, 'x' FROM generate_series(1, 20) g;
CREATE PUBLICATION pub_a FOR TABLE a;
CREATE PUBLICATION pub_b FOR TABLE b;
