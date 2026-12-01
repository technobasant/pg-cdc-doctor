# Scenario matrix

Generated 2026-12-01 by `scripts/matrix.py`. Each cell is the verdict against the scenario's `expect.json`, then the finding counts as fail/warn/info. `n/a` means the scenario needs a newer PostgreSQL than that column.

Servers (plain `postgres:<major>` images):

- 13: PostgreSQL 13.23 (Debian 13.23-1.pgdg13+1) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 14: PostgreSQL 14.24 (Debian 14.24-1.pgdg13+2) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 15: PostgreSQL 15.19 (Debian 15.19-1.pgdg13+2) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 16: PostgreSQL 16.15 (Debian 16.15-1.pgdg13+2) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 17: PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 18: PostgreSQL 18.7 (Debian 18.7-1.pgdg13+5) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit

| scenario | PG 13 | PG 14 | PG 15 | PG 16 | PG 17 | PG 18 |
|---|---|---|---|---|---|---|
| `cdc001_managed_hints` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc001_wal_level_replica` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc002_no_free_slots` | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 |
| `cdc002_one_free_slot` | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 |
| `cdc003_no_free_wal_senders` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc004_unbounded_slot_wal` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc005_wal_sender_timeout_zero` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc006_no_replication_role` | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc006_rds_replication_member` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc006_replication_attribute` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc007_no_select` | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc008_prepared_xact` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc009_long_xact` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc009_short_xact_not_flagged` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc020_extended` | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 |
| `cdc020_lost` | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 |
| `cdc020_unreserved` | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 |
| `cdc021_inactive_slot` | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 |
| `cdc022_retained_wal_over_limit` | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 |
| `cdc023_slot_missing` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc023_slot_pgoutput_ok` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc023_slot_wrong_plugin` | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 |
| `cdc030_index_identity_ok` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc030_no_pk_default` | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc031_replica_identity_nothing` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc032_replica_identity_full` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc033_toast_default_identity` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc034_temp_table_excluded` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc034_unlogged_table` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc035_partitioned_not_via_root` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc035_via_root_ok` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc040_publication_missing` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc041_missing_actions` | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 |
| `cdc042_column_list_ok` | n/a | n/a | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc042_column_list_omits_identity` | n/a | n/a | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc043_row_filter_on_identity_ok` | n/a | n/a | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc043_row_filter_outside_identity` | n/a | n/a | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc044_table_not_in_publication` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc045_generated_columns` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc045_generated_columns_pg18_none` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/2 |
| `cdc045_generated_columns_pg18_stored` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/2 |
| `clean` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `clean_all_tables` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| **passed** | **37/37** | **37/37** | **41/41** | **41/41** | **41/41** | **43/43** |
