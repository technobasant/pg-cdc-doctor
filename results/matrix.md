# Scenario matrix

Generated 2026-12-01 by `scripts/matrix.py`. Each cell is the verdict against the scenario's `expect.json`, then the finding counts as fail/warn/info. `n/a` means the scenario does not apply to that PostgreSQL version (it needs a newer one, or it is about servers older than 17).

Servers (plain `postgres:<major>` images):

- 13: PostgreSQL 13.23 (Debian 13.23-1.pgdg13+1) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 14: PostgreSQL 14.24 (Debian 14.24-1.pgdg13+2) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 15: PostgreSQL 15.19 (Debian 15.19-1.pgdg13+2) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 16: PostgreSQL 16.15 (Debian 16.15-1.pgdg13+2) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 17: PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 18: PostgreSQL 18.7 (Debian 18.7-1.pgdg13+5) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
- 19: PostgreSQL 19.0 (Debian 19.0-2.pgdg13+1) on aarch64-unknown-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit

| scenario | PG 13 | PG 14 | PG 15 | PG 16 | PG 17 | PG 18 | PG 19 |
|---|---|---|---|---|---|---|---|
| `cdc001_managed_hints` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 0/1/1 |
| `cdc001_pg19_replica_noslot` | n/a | n/a | n/a | n/a | n/a | n/a | PASS 0/1/1 |
| `cdc001_pg19_replica_slot` | n/a | n/a | n/a | n/a | n/a | n/a | PASS 0/2/1 |
| `cdc001_wal_level_replica` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | n/a |
| `cdc002_no_free_slots` | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 |
| `cdc002_one_free_slot` | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 |
| `cdc003_no_free_wal_senders` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc004_unbounded_slot_wal` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc005_wal_sender_timeout_zero` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc006_no_replication_role` | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc006_rds_replication_member` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc006_replication_attribute` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc007_no_select` | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc008_prepared_xact` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc009_long_xact` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc009_read_only_xact_not_flagged` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc009_short_xact_not_flagged` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc009_xact_visible_without_stats_role` | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 |
| `cdc010_end_of_life_version_wording` | PASS 0/0/1 | PASS 0/0/1 | n/a | n/a | n/a | n/a | n/a |
| `cdc020_extended` | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 |
| `cdc020_lost` | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 |
| `cdc020_unreserved` | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 | PASS 1/1/2 |
| `cdc021_inactive_slot` | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 |
| `cdc022_retained_wal_over_limit` | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 |
| `cdc023_slot_missing` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc023_slot_pgoutput_ok` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc023_slot_wrong_plugin` | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 |
| `cdc030_index_identity_ok` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc030_mixed_case_table_fix_is_quoted` | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc030_no_pk_default` | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc031_replica_identity_index_dropped` | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc031_replica_identity_nothing` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc032_replica_identity_full` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc033_toast_default_identity` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc034_temp_table_excluded` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc034_unlogged_table` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc035_partitioned_not_via_root` | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 | PASS 0/1/1 |
| `cdc035_via_root_ok` | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc040_publication_missing` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc041_missing_actions` | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 | PASS 0/2/1 |
| `cdc042_column_list_ok` | n/a | n/a | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc042_column_list_omits_identity` | n/a | n/a | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc042_full_identity_column_list_all` | n/a | n/a | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc042_full_identity_column_list_subset` | n/a | n/a | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 | PASS 1/0/2 |
| `cdc043_row_filter_on_identity_ok` | n/a | n/a | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 | PASS 0/0/1 |
| `cdc043_row_filter_outside_identity` | n/a | n/a | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc044_table_not_in_publication` | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 | PASS 1/0/1 |
| `cdc045_generated_columns` | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 | PASS 0/0/2 |
| `cdc045_generated_columns_pg18_none` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/2 | PASS 0/0/2 |
| `cdc045_generated_columns_pg18_stored` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/2 | PASS 0/0/2 |
| `cdc045_pg18_column_list_names_stored_column` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/2 | PASS 0/0/2 |
| `cdc045_pg18_column_list_omits_stored_column` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/2 | PASS 0/0/2 |
| `cdc050_no_failover_before_17` | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | n/a | n/a | n/a |
| `cdc051_slot_without_failover` | n/a | n/a | n/a | n/a | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 |
| `cdc052_no_synchronized_standby_slots` | n/a | n/a | n/a | n/a | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 |
| `cdc053_inactive_physical_slot` | n/a | n/a | n/a | n/a | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc053_logical_slot_named` | n/a | n/a | n/a | n/a | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 |
| `cdc053_missing_slot` | n/a | n/a | n/a | n/a | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc055_sync_replication_slots_off` | n/a | n/a | n/a | n/a | PASS 1/2/4 | PASS 1/2/4 | PASS 1/2/4 |
| `cdc056_hot_standby_feedback_off` | n/a | n/a | n/a | n/a | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc057_primary_slot_name_empty` | n/a | n/a | n/a | n/a | PASS 2/0/4 | PASS 2/0/4 | PASS 2/0/4 |
| `cdc058_conninfo_without_dbname` | n/a | n/a | n/a | n/a | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc059_slot_not_synced` | n/a | n/a | n/a | n/a | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 |
| `cdc060_default_plugin_decoderbufs` | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 |
| `cdc061_wrong_database` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc062_all_tables_not_superuser` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc062_disabled_publication_missing` | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 |
| `cdc062_filtered_not_owner` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc063_filtered_adds_table` | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 |
| `cdc063_table_missing_from_publication` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc064_slot_active` | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 |
| `cdc064_slot_wrong_plugin` | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 |
| `cdc065_failover_not_requested` | n/a | n/a | n/a | n/a | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 |
| `cdc065_failover_on_old_server` | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | n/a | n/a | n/a |
| `cdc065_slot_exists_without_failover` | n/a | n/a | n/a | n/a | PASS 0/3/4 | PASS 0/3/4 | PASS 0/3/4 |
| `cdc066_no_heartbeat` | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 |
| `clean` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `clean_all_tables` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `clean_debezium` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `clean_failover` | n/a | n/a | n/a | n/a | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| **passed** | **55/55** | **55/55** | **60/60** | **60/60** | **71/71** | **75/75** | **76/76** |
