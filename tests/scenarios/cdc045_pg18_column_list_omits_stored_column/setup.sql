CREATE TABLE g (id int PRIMARY KEY, a int, b int GENERATED ALWAYS AS (a * 2) STORED);
CREATE PUBLICATION p FOR TABLE g (id, a) WITH (publish_generated_columns = stored);
