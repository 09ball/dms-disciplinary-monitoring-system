---
status: accepted
---

# The Decision Tree advises; the rulebook and the Prefect decide

The rulebook (`model_store/handbook_rules.json`) is the only source of policy. The Decision Tree is
a visible, clearly labelled, experimental advisory. It is trained deterministically from the
rulebook's own 528 validated profiles (recurrence 0-10, year levels 1-4) using only category,
severity, recurrence and year level. It never finalizes a sanction, and circumstances are never model
inputs. The Prefect of Discipline makes and records every final decision explicitly.

The model artifact carries its model version and the rulebook version it was trained for. A missing,
malformed or stale artifact withholds the model suggestion and reports it as unavailable; unrelated
workflows continue, and the Prefect can still decide from the rulebook baseline and departure policy.
A suggestion outside the rulebook's permitted outcomes is shown but marked non-actionable, never
silently coerced into a different class. A decision that departs from the rulebook baseline must carry
a nonblank written reason. The stripped reason is stored on the sanction, the decision is audited as
`DECISION_OVERRIDDEN`, and any class permitted by the section 4.6 severity limits may be chosen;
class-step distance, listed circumstances and justification prefixes do not gate the decision. Limits
L-1 (a Minor offense never receives Dismissal) and L-2 (a Grave offense is never sanctioned below
Community Service) remain hard. A baseline decision stores no override reason and is audited as
`DECISION_APPROVED`. A missing or blank reason is a validation failure that leaves the sanction
unchanged and writes no decision audit entry.

Deadline transitions run through the idempotent `advance_deadlines` Django management command. The
deployment host invokes it hourly; no Celery/Redis broker or worker is part of the approved
architecture. Because the repository's accepted session-authentication decision (ADR 0001) stands,
the model is served only inside this Django process and no separate inference service is introduced.
