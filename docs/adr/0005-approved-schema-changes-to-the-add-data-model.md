---
status: accepted
---

# Approved changes to the data model in the deliverables

The proof of concept departs from the D2/D3 data model in these approved ways: `Appeal.sanction_id` is unique, so a sanction has at most one appeal (the diagrams show one-to-many); `Sanction` gains four nullable fields, `required_hours`, `service_activity`, `suspension_days` and `effective_from`, because the deliverables describe community-service hours and suspension timing without anywhere to store them; and `AuditTrail.performed_by` may be empty for system events (ADR 0002). Beyond that, status columns are limited to the approved value lists by database constraints, `Offense.handbook_section` is unique, and `UserAccount.last_login` is removed so the account table keeps only the approved columns.

Several rules the specification assigns to the services are also enforced by the database, as defence in depth. They only restate what the specification says, but they are stricter than its literal list of database rules, so they are named here: a sanction's decision fields (`final_sanction`, `decided_by`, `decided_at`) are empty exactly while it is RECOMMENDED; Community Service terms (`required_hours`, `service_activity`) and Suspension terms (`suspension_days`, `effective_from`) are present, and complete, exactly for that final class; a Dismissal is never COMPLETED; a service-log entry has a verifier and time exactly once it is no longer PENDING; a student account is linked to a student exactly when its role is Student; and `evidence_path` must be a JSON list. If a later stage needs a state one of these forbids, change the constraint with a migration and amend this record.
