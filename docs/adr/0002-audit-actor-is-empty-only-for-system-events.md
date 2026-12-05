---
status: accepted
---

# The audit actor may be empty, but only for the two system events

The deliverables draw exactly one user per audit entry, yet the Warning and Dismissal transitions that happen when an appeal deadline passes have no person behind them. `AuditTrail.performed_by` is therefore optional, and a database check allows it to be empty exactly for `SYSTEM_WARNING_COMPLETED` and `SYSTEM_DISMISSAL_EFFECTIVE` (which must concern a Sanction). Crediting a person who did not act, or inventing a system role or user, were rejected.

One name keeps a word the glossary avoids: the approved action `CASE_RECORD_VIEWED` says "case" but means a view of an incident report or sanction record.

The table is also append-only inside SQL Server: an `INSTEAD OF UPDATE, DELETE` trigger refuses changes even to raw SQL. The trigger raises with `RAISERROR`, not `THROW`: inside a trigger `THROW` silently rolls back the whole transaction without Django noticing, which could let the rest of a unit of work commit on its own.
