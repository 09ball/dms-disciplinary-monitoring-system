# DMS

Disciplinary Monitoring System: a Django proof of concept for the fictional POC-CSD rulebook.
Reporter, Prefect, student and clearance workflows share Django sessions and role checks.

- Decision Tree governance: `docs/adr/0007-decision-tree-governance-and-versioning.md`
- JSON API contract (OpenAPI 3.0): `docs/openapi.json`

The rulebook remains authoritative, the Decision Tree is experimental advice and never finalizes a
sanction.

## Demo accounts

Create one ready-to-use login per role with:

```sh
make seed-demo
```

Sign in at <https://localhost:8443/accounts/login/> (the stack must already be running).

| Username         | Full name     | Role      | Student number |
| ---------------- | ------------- | --------- | -------------- |
| `demo.admin`     | Demo Admin    | ADMIN     | —              |
| `demo.reporter`  | Demo Reporter | REPORTER  | —              |
| `demo.prefect`   | Demo Prefect  | PREFECT   | —              |
| `demo.clearance` | Demo Clearance | CLEARANCE | —              |
| `demo.student`   | Demo Student  | STUDENT   | HSU-2026-0003  |

All five accounts share the password `Harbor-Lantern-42!`.

> **Warning:** this fixed password is for the proof-of-concept only. Never reuse it in a real
> deployment.

The command is create-only-if-missing: re-running `make seed-demo` creates nothing and changes nothing.
It will **not** repair an existing account, so if a demo password is changed later, re-running the
command will not restore it.
