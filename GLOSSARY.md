# Disciplinary Violation Monitoring

The language of a university's student-discipline process as this system models it: a reporter files an incident, a Decision Tree advises, the Prefect of Discipline decides, and the student may appeal. The university and its rulebook are fictional (a proof of concept).

## Language

**Rulebook**:
The fictional Proposed POC Code of Student Discipline (POC-CSD) of a hypothetical university; the only policy the system applies.
_Avoid_: Student handbook, official handbook

**Offense**:
An act the rulebook lists and a student can be reported for; it has one category and one severity and is identified by its rulebook section.
_Avoid_: Infraction, violation

**Category**:
One of five groups of offenses: Conduct & Decorum, Academic Integrity, Property, Safety & Prohibited Items, Offenses Against Persons.

**Severity**:
How serious an offense is: Minor, Major or Grave.

**Reporter**:
A faculty member or campus security officer who files incident reports.

**Incident Report**:
A reporter's account of a suspected offense by one student; an allegation until the Prefect substantiates it.
_Avoid_: Case, referral

**Evidence**:
Photos or documents a reporter attaches to an incident report.

**Substantiation**:
The Prefect's finding that an incident report is established, which turns it into a violation, or is not.

**Violation**:
A substantiated incident report.
_Avoid_: Offense, infraction

**Recurrence**:
How many earlier violations in the same category the student has on their whole record; fixed when the violation is recorded.
_Avoid_: Repeat count, prior offenses

**Recommendation**:
The Decision Tree's advisory sanction class for a violation; it never binds the Prefect.
_Avoid_: Prediction, decision

**Sanction**:
The consequence recommended for, and then decided on, a violation: Warning/Reprimand, Community Service, Suspension or Dismissal.
_Avoid_: Penalty, punishment

**Finalization**:
The Prefect's decision that fixes a sanction; it is also the moment the student is notified.

**Notice Date**:
The local calendar date on which a finalized sanction is shown to the student; the appeal count starts the day after.

**Override**:
A finalized sanction whose class differs from the recommended class; it always carries the Prefect's written justification.

**Circumstance**:
An aggravating or mitigating factor the Prefect weighs when deciding; never an input to the Decision Tree.

**Appeal**:
A student's single request, made within ten days of the notice date, for a sanction to be reviewed.

**Stay**:
The automatic pause of a sanction's enforcement while a timely appeal is unresolved.

**Standing**:
Whether a student has an open sanction: Cleared or Pending Sanction.

**Clearance**:
Standing as clearance officers and the Registrar see it, and nothing more: Cleared or Pending Sanction.

**Badge**:
The student's own summary of their situation: Clean Standing, Active Notice or Under Sanction.

**Student Information System (SIS)**:
The university's read-only system of record for who a student is and whether they are enrolled.

**Audit Trail**:
The append-only record of key actions; the two automatic transitions are recorded as system events with no person attached.
