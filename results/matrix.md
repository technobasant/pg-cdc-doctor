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
| `cdc001_managed_hints` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 0/1/4 |
| `cdc001_pg19_replica_noslot` | n/a | n/a | n/a | n/a | n/a | n/a | PASS 0/1/3 |
| `cdc001_pg19_replica_slot` | n/a | n/a | n/a | n/a | n/a | n/a | PASS 0/2/3 |
| `cdc001_wal_level_replica` | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | n/a |
| `cdc002_no_free_slots` | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 |
| `cdc002_one_free_slot` | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 |
| `cdc003_no_free_wal_senders` | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc004_unbounded_slot_wal` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 |
| `cdc005_datastream_short_timeout` | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 |
| `cdc005_dms_zero_accepted` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/2/3 |
| `cdc005_fivetran_default_timeout` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/2/3 |
| `cdc005_wal_sender_timeout_zero` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 |
| `cdc006_no_replication_role` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc006_rds_replication_member` | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 |
| `cdc006_replication_attribute` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc007_no_select` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc008_prepared_xact` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 |
| `cdc009_long_xact` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 |
| `cdc009_read_only_xact_not_flagged` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc009_short_xact_not_flagged` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc009_xact_visible_without_stats_role` | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 |
| `cdc010_end_of_life_version_wording` | PASS 0/0/2 | PASS 0/0/2 | n/a | n/a | n/a | n/a | n/a |
| `cdc011_aurora_function_simulated` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc011_plain_server_no_service` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc011_rds_markers_simulated` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc011_service_flag_crunchy` | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 0/1/4 |
| `cdc011_service_flag_none` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc012_azure_failover_slots_simulated` | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 |
| `cdc012_rds_limited_slot_wal_simulated` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc012_rds_unbounded_slot_wal_simulated` | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 |
| `cdc013_direct_connection_not_a_pooler` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc014_idle_timeout_short` | n/a | n/a | n/a | n/a | n/a | PASS 0/2/2 | PASS 0/2/2 |
| `cdc014_idle_timeout_two_days` | n/a | n/a | n/a | n/a | n/a | PASS 0/1/2 | PASS 0/1/2 |
| `cdc016_datastream_senders_not_above_slots` | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 |
| `cdc016_dms_default_workers` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/2/3 |
| `cdc016_dms_sized_ok` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/1/3 |
| `cdc017_airbyte_below_range` | PASS 1/0/3 | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc017_airbyte_in_range` | n/a | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc017_fivetran_above_range` | n/a | n/a | n/a | n/a | n/a | n/a | PASS 0/2/3 |
| `cdc020_extended` | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 |
| `cdc020_lost` | PASS 2/1/4 | PASS 2/2/3 | PASS 2/2/3 | PASS 2/2/3 | PASS 2/2/3 | PASS 2/2/3 | PASS 2/2/3 |
| `cdc020_unreserved` | PASS 1/1/4 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 |
| `cdc021_inactive_slot` | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 |
| `cdc022_retained_wal_over_limit` | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 |
| `cdc023_debezium_test_decoding` | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 |
| `cdc023_dms_test_decoding_ok` | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/3/2 |
| `cdc023_slot_missing` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc023_slot_pgoutput_ok` | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 |
| `cdc023_slot_wrong_plugin` | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 | PASS 0/2/2 |
| `cdc024_slot_healthy` | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 |
| `cdc024_slot_wal_removed` | PASS 2/1/4 | PASS 2/2/3 | PASS 2/2/3 | PASS 2/2/3 | PASS 2/2/3 | PASS 2/2/3 | PASS 2/2/3 |
| `cdc025_catalog_xmin_fail` | n/a | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 |
| `cdc025_catalog_xmin_ok` | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 |
| `cdc025_catalog_xmin_warn` | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 | PASS 1/2/3 |
| `cdc026_no_spill` | n/a | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 | PASS 0/1/4 |
| `cdc026_spill_warn` | n/a | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 | PASS 0/2/4 |
| `cdc027_budget_ample` | n/a | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc027_budget_short` | n/a | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 |
| `cdc027_rate_unknown_13` | PASS 1/0/3 | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc027_unbounded` | PASS 1/1/3 | PASS 1/1/3 | PASS 1/1/3 | PASS 1/1/3 | PASS 1/1/3 | PASS 1/1/3 | PASS 1/1/3 |
| `cdc029_before_16` | PASS 1/1/1 | PASS 1/1/1 | PASS 1/1/1 | n/a | n/a | n/a | n/a |
| `cdc029_feedback_off_no_slot` | n/a | n/a | n/a | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 | PASS 1/2/1 |
| `cdc029_standby_ok` | n/a | n/a | n/a | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 | PASS 0/1/2 |
| `cdc030_index_identity_ok` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc030_mixed_case_table_fix_is_quoted` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc030_no_pk_default` | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 |
| `cdc031_replica_identity_index_dropped` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc031_replica_identity_nothing` | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc032_replica_identity_full` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc033_toast_default_identity` | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 |
| `cdc034_temp_table_excluded` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc034_unlogged_table` | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc035_partitioned_not_via_root` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 |
| `cdc035_via_root_ok` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc036_lakeflow_toast_needs_full` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc036_materialize_default_identity` | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 |
| `cdc037_airbyte_no_pk` | PASS 3/0/6 | PASS 2/0/6 | PASS 2/0/6 | PASS 2/0/6 | PASS 2/0/6 | PASS 2/0/6 | PASS 2/0/6 |
| `cdc037_datastream_full_identity_ok` | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 |
| `cdc037_datastream_no_pk_default` | PASS 2/2/5 | PASS 2/2/5 | PASS 2/2/5 | PASS 2/2/5 | PASS 2/2/5 | PASS 2/2/5 | PASS 2/2/5 |
| `cdc038_snapshot_size` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc039_datastream_truncate_ignored` | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 | PASS 0/2/5 |
| `cdc039_materialize_truncate_error` | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 | PASS 1/1/4 |
| `cdc039_materialize_truncate_not_published` | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc040_dms_needs_no_publication` | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/1/3 | PASS 0/2/3 |
| `cdc040_publication_missing` | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc041_missing_actions` | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 | PASS 0/2/3 |
| `cdc042_column_list_ok` | n/a | n/a | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc042_column_list_omits_identity` | n/a | n/a | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc042_full_identity_column_list_all` | n/a | n/a | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc042_full_identity_column_list_subset` | n/a | n/a | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc043_row_filter_on_identity_ok` | n/a | n/a | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc043_row_filter_outside_identity` | n/a | n/a | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc044_table_not_in_publication` | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc045_generated_columns` | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc045_generated_columns_pg18_none` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/4 | PASS 0/0/4 |
| `cdc045_generated_columns_pg18_stored` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/4 | PASS 0/0/4 |
| `cdc045_pg18_column_list_names_stored_column` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/4 | PASS 0/0/4 |
| `cdc045_pg18_column_list_omits_stored_column` | n/a | n/a | n/a | n/a | n/a | PASS 0/0/4 | PASS 0/0/4 |
| `cdc046_materialize_via_root` | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 | PASS 2/1/3 |
| `cdc046_openflow_partitioned_not_via_root` | PASS 1/1/3 | PASS 1/2/2 | PASS 1/2/2 | PASS 1/2/2 | PASS 1/2/2 | PASS 1/2/2 | PASS 1/2/2 |
| `cdc047_redpanda_all_tables` | PASS 2/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 | PASS 1/0/4 |
| `cdc047_redpanda_table_list_ok` | PASS 1/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 | PASS 0/0/4 |
| `cdc047_redpanda_tables_in_schema` | n/a | n/a | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 | PASS 1/0/3 |
| `cdc050_no_failover_before_17` | PASS 0/2/6 | PASS 0/2/6 | PASS 0/2/6 | PASS 0/2/6 | n/a | n/a | n/a |
| `cdc051_slot_without_failover` | n/a | n/a | n/a | n/a | PASS 0/2/6 | PASS 0/2/6 | PASS 0/2/6 |
| `cdc052_no_synchronized_standby_slots` | n/a | n/a | n/a | n/a | PASS 0/2/6 | PASS 0/2/6 | PASS 0/2/6 |
| `cdc053_inactive_physical_slot` | n/a | n/a | n/a | n/a | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc053_logical_slot_named` | n/a | n/a | n/a | n/a | PASS 1/1/6 | PASS 1/1/6 | PASS 1/1/6 |
| `cdc053_missing_slot` | n/a | n/a | n/a | n/a | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc055_sync_replication_slots_off` | n/a | n/a | n/a | n/a | PASS 1/2/6 | PASS 1/2/6 | PASS 1/2/6 |
| `cdc056_hot_standby_feedback_off` | n/a | n/a | n/a | n/a | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc057_primary_slot_name_empty` | n/a | n/a | n/a | n/a | PASS 2/0/6 | PASS 2/0/6 | PASS 2/0/6 |
| `cdc058_conninfo_without_dbname` | n/a | n/a | n/a | n/a | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc059_slot_not_synced` | n/a | n/a | n/a | n/a | PASS 0/2/6 | PASS 0/2/6 | PASS 0/2/6 |
| `cdc060_default_plugin_decoderbufs` | PASS 0/1/8 | PASS 0/1/8 | PASS 0/1/8 | PASS 0/1/8 | PASS 0/1/8 | PASS 0/1/8 | PASS 0/1/8 |
| `cdc061_wrong_database` | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc062_all_tables_not_superuser` | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc062_disabled_publication_missing` | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 |
| `cdc062_filtered_not_owner` | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc063_filtered_adds_table` | PASS 0/0/7 | PASS 0/0/7 | PASS 0/0/7 | PASS 0/0/7 | PASS 0/0/7 | PASS 0/0/7 | PASS 0/0/7 |
| `cdc063_table_missing_from_publication` | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc064_slot_active` | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 |
| `cdc064_slot_wrong_plugin` | PASS 1/1/6 | PASS 1/1/6 | PASS 1/1/6 | PASS 1/1/6 | PASS 1/1/6 | PASS 1/1/6 | PASS 1/1/6 |
| `cdc065_failover_not_requested` | n/a | n/a | n/a | n/a | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 |
| `cdc065_failover_on_old_server` | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | n/a | n/a | n/a |
| `cdc065_slot_exists_without_failover` | n/a | n/a | n/a | n/a | PASS 0/3/6 | PASS 0/3/6 | PASS 0/3/6 |
| `cdc066_flush_lsn_source_false` | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 |
| `cdc066_lsn_flush_manual` | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 |
| `cdc066_no_heartbeat` | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 | PASS 0/1/6 |
| `cdc067_heartbeat_not_published` | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 | PASS 0/1/5 |
| `cdc067_heartbeat_not_writable` | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 | PASS 1/1/5 |
| `cdc067_heartbeat_ok` | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 |
| `cdc067_heartbeat_table_missing` | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 |
| `cdc068_signal_not_published` | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 |
| `cdc068_signal_ok` | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 |
| `cdc068_signal_table_missing` | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 |
| `cdc068_signal_wrong_columns` | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 | PASS 1/0/6 |
| `cdc069_incremental_snapshot_no_key` | PASS 1/1/7 | PASS 1/1/7 | PASS 1/1/7 | PASS 1/1/7 | PASS 1/1/7 | PASS 1/1/7 | PASS 1/1/7 |
| `cdc069_message_key_columns_ok` | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 | PASS 1/0/7 |
| `cdc070_capacity_ok` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc070_no_sync_workers` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc070_one_worker_two_subscriptions` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc071_column_list_respected` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc071_column_missing` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc071_ok` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc071_table_missing` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc071_type_differs` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc071_unpublished_not_null_column` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc072_full_index_16plus` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc072_full_index_pre16` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc072_full_no_index` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc072_key_not_published` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc072_no_key_on_subscriber` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc072_ok` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc073_sequence_behind_pre19` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc073_sequence_refresh_19` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc074_apply_conflict` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc074_subscription_disabled` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc075_inactive_slot` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc075_slot_missing` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc077_large_object_columns` | PASS 0/3/4 | PASS 0/3/4 | PASS 0/3/4 | PASS 0/3/4 | PASS 0/3/4 | PASS 0/3/4 | PASS 0/3/4 |
| `cdc077_oid_column_without_large_objects` | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 | PASS 0/0/3 |
| `cdc078_failover_off` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc078_pg16_not_applicable` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc079_lagging_not_ready` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc079_ready` | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| `cdc080_connect_unreachable` | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 | PASS 1/0/5 |
| `clean` | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 |
| `clean_all_tables` | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 | PASS 0/0/5 |
| `clean_debezium` | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 |
| `clean_failover` | n/a | n/a | n/a | n/a | PASS 0/0/6 | PASS 0/0/6 | PASS 0/0/6 |
| **passed** | **109/109** | **113/113** | **119/119** | **120/120** | **131/131** | **137/137** | **139/139** |
