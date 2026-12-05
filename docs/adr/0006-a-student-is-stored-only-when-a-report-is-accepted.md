---
status: accepted
---

# Looking a student up stores nothing

A student number is checked against the SIS read-only. The local `Student` row is created or refreshed only inside a transaction that records something about that student: accepting an incident report about them, or creating their own account (`create_user --role STUDENT`). A lookup, or a report that is rejected, leaves no trace of the student in the database. The price is that a report is validated against the SIS once at submission even if the reporter just looked the student up.
