CREATE EXTENSION lo;
CREATE DOMAIN myoid AS oid;
CREATE TABLE docs (id int PRIMARY KEY, body oid);
CREATE TABLE images (id int PRIMARY KEY, pic lo);
CREATE TABLE wrapped (id int PRIMARY KEY, ref myoid);
CREATE TABLE plain (id int PRIMARY KEY, note text);
SELECT lo_create(0);
CREATE PUBLICATION p FOR TABLE docs, images, wrapped, plain;
