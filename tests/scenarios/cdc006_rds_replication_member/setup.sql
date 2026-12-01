CREATE ROLE rds_replication;
CREATE ROLE cdc006_rds LOGIN PASSWORD 'pw';
GRANT rds_replication TO cdc006_rds;
CREATE TABLE t (id int PRIMARY KEY);
GRANT SELECT ON t TO cdc006_rds;
