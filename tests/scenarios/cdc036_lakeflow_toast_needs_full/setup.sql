CREATE TABLE t (id int PRIMARY KEY, body text);
CREATE TABLE plain (id int PRIMARY KEY, n int);
CREATE PUBLICATION p FOR TABLE t, plain;
