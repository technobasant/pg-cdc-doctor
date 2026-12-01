CREATE TABLE docs (id int PRIMARY KEY, body text, meta jsonb);
CREATE TABLE ints_only (id int PRIMARY KEY, n int, at timestamptz);
CREATE TABLE full_docs (id int PRIMARY KEY, body text);
ALTER TABLE full_docs REPLICA IDENTITY FULL;
