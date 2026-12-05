---
status: accepted
---

# The web process cannot change the schema

Two SQL Server logins exist. The migration login owns the schema and is used only by the one-shot `migrate` service; the web runtime login has `db_datareader` and `db_datawriter` and nothing else, and never receives the migration credentials. Without this the append-only audit trigger could be dropped by anyone who compromised the web process. Schema owners and server administrators remain outside the guarantee.
