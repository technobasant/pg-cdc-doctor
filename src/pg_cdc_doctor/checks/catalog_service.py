"""Catalogue entries for the managed services and inventory (WS3).

Provisional wording: the owning workstream rewrites each entry when it implements the check.
Merged into CHECKS at the bottom of catalog.py.
"""

from __future__ import annotations

CHECKS: dict[str, dict[str, str]] = {
    "CDC011": {
        "area": "service",
        "severity": "info",
        "name": "managed service detected",
        "what": "The server is a managed PostgreSQL service (RDS, Aurora, Cloud SQL, AlloyDB, "
        "Azure, Neon, Supabase, Crunchy, Aiven or DigitalOcean).",
        "why": "Managed services change how CDC prerequisites are set and which statements are "
        "allowed.",
        "fix": "Use the service-specific settings named in the other findings.",
        "versions": "13-19",
        "page": "",
    },
    "CDC012": {
        "area": "service",
        "severity": "warn (per risk)",
        "name": "managed-service CDC risk",
        "what": "A known CDC limitation of the detected managed service applies to this server.",
        "why": "Managed services restrict replication settings, slot handling or failover in ways "
        "that can break a consumer.",
        "fix": "Follow the service-specific fix named in the finding.",
        "versions": "13-19",
        "page": "",
    },
    "CDC013": {
        "area": "service",
        "severity": "warn",
        "name": "DSN goes through a connection pooler",
        "what": "The connection looks like it goes through a pooler (for example PgBouncer or a "
        "managed pooler endpoint).",
        "why": "A logical consumer needs a direct replication connection; a pooler cannot carry "
        "the replication protocol.",
        "fix": "Connect the consumer to the database directly, not through the pooler.",
        "versions": "13-19",
        "page": "protocol-replication.html",
    },
    "CDC038": {
        "area": "tables",
        "severity": "info",
        "name": "initial snapshot size",
        "what": "The captured tables hold this much data, which the consumer's initial snapshot "
        "has to read.",
        "why": "The size drives snapshot duration and the WAL that piles up behind the slot while "
        "it runs.",
        "fix": "Plan the snapshot window and the slot's WAL budget for this volume.",
        "versions": "13-19",
        "page": "functions-admin.html#FUNCTIONS-ADMIN-DBSIZE",
    },
    "CDC077": {
        "area": "tables",
        "severity": "warn (per table)",
        "name": "large objects are not replicated",
        "what": "A captured table has columns that reference large objects (oid, lo) or the "
        "database has large objects.",
        "why": "Logical replication does not carry large object contents, so the target receives "
        "only the references.",
        "fix": "Store the data in bytea columns, or replicate large objects by another route.",
        "versions": "13-19",
        "page": "logical-replication-restrictions.html",
    },
}
