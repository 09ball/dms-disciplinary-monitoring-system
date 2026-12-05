---
status: accepted
---

# Several evidence files are listed in the single `evidence_path` column

The approved model has one `evidence_path` column per incident, but a report may carry up to five files and no new entity is allowed. The column holds a JSON list of paths relative to the evidence root. The cost is that per-file details (original name, size, hash) are not recorded; file names are server-chosen random names precisely so that nothing from the client reaches the file system.
