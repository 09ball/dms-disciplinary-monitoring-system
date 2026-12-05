---
status: accepted
---

# Denied access gets its own audit action

D5 TC-06 requires an authenticated Student's refused attempt on another student's incident to be
recorded in the security audit trail. None of the approved actions means "refused": crediting
`CASE_RECORD_VIEWED` would assert a view that did not happen, and the actor rules in ADR 0002
reserve the actor-less shape for the two system transitions. A new explicit action, `ACCESS_DENIED`,
is therefore added.

`ACCESS_DENIED` is a person action. `AuditTrail.performed_by` must name the authenticated account
that was refused, `entity_name` names the requested entity (`IncidentReport`) and `record_id` is the
requested id. No incident content is copied into the audit row, and the refusal response is the same
whether the id exists or not. This is additive: every existing action code and every existing row is
left untouched.

The controlled vocabulary is also a database check constraint, so
`audit/migrations/0003_access_denied_action.py` widens that constraint and updates the field choices.
The append-only trigger from migration 0002 and the actor-iff-person constraint are not changed;
ADR 0002's two system-action exceptions still stand. The migration login applies the change, and the
runtime login still cannot alter the schema (ADR 0003).
