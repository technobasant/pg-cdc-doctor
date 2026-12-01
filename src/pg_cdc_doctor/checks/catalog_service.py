"""Catalogue entries for the managed services and inventory (WS3).

Merged into CHECKS at the bottom of catalog.py. The markers and the risks behind CDC011 and
CDC012 are in service.py, each with its public source URL.
"""

from __future__ import annotations

CHECKS: dict[str, dict[str, str]] = {
    "CDC011": {
        "area": "service",
        "severity": "info",
        "name": "managed service detected",
        "what": "The server shows a setting, role, function or extension that a managed "
        "PostgreSQL service's documentation mentions (RDS, Aurora, Cloud SQL, AlloyDB, Azure, "
        "Supabase, Neon or Aiven). The finding names the service and the marker that matched.",
        "why": "Managed services change how the CDC prerequisites are set: ALTER SYSTEM is often "
        "unavailable and the knob is a parameter group, a flag or a console setting. The markers "
        "come from the vendors' documentation and have not been checked on live services, so "
        "detection is best-effort. Crunchy Bridge, DigitalOcean and Timescale document no SQL "
        "marker and are not detected.",
        "fix": "Change settings through the service's own knobs. ALTER SYSTEM statements in the "
        "generated fix SQL are turned into a comment that names the service's setting.",
        "versions": "13-19",
        "page": "logical-replication.html",
        "links": "[RDS](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/"
        "PostgreSQL.Concepts.General.FeatureSupport.LogicalReplication.html), "
        "[Aurora](https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/"
        "AuroraPostgreSQL.Replication.Logical.html), "
        "[Cloud SQL](https://docs.cloud.google.com/sql/docs/postgres/replication/"
        "configure-logical-replication), "
        "[AlloyDB](https://docs.cloud.google.com/alloydb/docs/reference/alloydb-flags), "
        "[Azure](https://learn.microsoft.com/en-us/azure/postgresql/configure-maintain/"
        "concepts-logical), "
        "[Supabase](https://supabase.com/docs/guides/database/custom-postgres-config), "
        "[Neon](https://neon.com/docs/guides/logical-replication-neon), "
        "[Aiven](https://aiven.io/docs/products/postgresql/howto/setup-logical-replication)",
    },
    "CDC012": {
        "area": "service",
        "severity": "warn (per risk)",
        "name": "managed-service CDC risk",
        "what": "A CDC risk that the detected service's own documentation describes applies to "
        "this server's version or settings. Each finding names the risk and links the vendor "
        "page it comes from. The risks covered: an unread slot filling the storage (RDS, "
        "Aurora, Cloud SQL, Azure, Supabase, when max_slot_wal_keep_size is unlimited), slots "
        "lost on a high-availability failover (Azure), logical decoding from a replica "
        "(Aurora, Cloud SQL 15 and earlier), slots removed or not recovered (Neon, Aiven).",
        "why": "The managed services restrict slot handling, failover and replicas in ways the "
        "community documentation does not mention, and a stalled or lost slot breaks the "
        "consumer.",
        "fix": "Follow the fix in the finding; it names the service's own setting where the "
        "vendor documents one.",
        "versions": "13-19",
        "page": "logicaldecoding-explanation.html",
    },
    "CDC013": {
        "area": "service",
        "severity": "warn",
        "name": "DSN goes through a connection pooler",
        "what": "The host or port of the DSN looks like a connection pooler: a Neon -pooler "
        "host, a Supabase pooler host, or port 6432 (PgBouncer's default).",
        "why": "A logical consumer opens a replication connection and keeps it open; Neon "
        "documents that this is not compatible with a pooler. This tool only runs SELECT and "
        "SHOW, which work through a pooler, so the check is about the DSN the consumer uses. "
        "It is a guess from the host name and port.",
        "fix": "Connect the consumer to the database's direct connection string, not the "
        "pooled one.",
        "versions": "13-19",
        "page": "protocol-replication.html",
        "links": "[Neon](https://neon.com/docs/guides/logical-replication-neon), "
        "[PgBouncer config](https://www.pgbouncer.org/config.html)",
    },
    "CDC038": {
        "area": "tables",
        "severity": "info",
        "name": "initial snapshot size",
        "what": "The tables in scope hold this much data on disk (table plus TOAST, no indexes, "
        "unlogged tables left out), which the consumer's initial snapshot has to read. "
        "Partitions are counted once.",
        "why": "The size drives how long the snapshot takes and how much WAL piles up behind the "
        "slot while it runs. The figure includes dead space, so the snapshot may read less.",
        "fix": "Plan the snapshot window and the slot's WAL budget for this volume, and compare "
        "it with max_slot_wal_keep_size.",
        "versions": "13-19",
        "page": "functions-admin.html#FUNCTIONS-ADMIN-DBSIZE",
    },
    "CDC077": {
        "area": "tables",
        "severity": "warn (per table)",
        "name": "large objects are not replicated",
        "what": "A table in scope has a column of type lo, or of type oid when the database has "
        "large objects (also through a domain over those types).",
        "why": "Logical replication does not carry large objects: the subscriber receives the "
        "oid values, not the contents. A column of type oid can hold any OID, so it is flagged "
        "only where large objects exist.",
        "fix": "Store the data in bytea columns, or move the large objects to the target by "
        "another route.",
        "versions": "13-19",
        "page": "logical-replication-restrictions.html",
    },
}
