# DMS

Disciplinary Monitoring System: a Django proof of concept for the fictional POC-CSD rulebook.
Reporter, Prefect, student and clearance workflows share Django sessions and role checks.

- Decision Tree governance: `docs/adr/0007-decision-tree-governance-and-versioning.md`
- JSON API contract (OpenAPI 3.0): `docs/openapi.json`

The rulebook remains authoritative, the Decision Tree is experimental advice and never finalizes a
sanction.

## Tech stack

- **Backend:** Python 3.12 (`python:3.12-slim-bookworm`), Django 5.2.19, Gunicorn 27.0.1, and
  SQL Server access through `mssql-django` 2.0.0 / `pyodbc` 5.5.0 with Microsoft ODBC Driver 18.
  The advisory decision tree uses scikit-learn 1.9.1 and joblib 1.6.0. Runtime pins are in
  `requirements.txt`.
- **Frontend:** TypeScript 7.0.2 compiled to static JavaScript with Bootstrap 5.3.9 vendored at
  build time on Node 24 (`node:24-slim`); there is no SPA framework. Tests use Node's built-in
  `node --test` runner with jsdom 31.0.1, and the `typecheck`, `build`, and `test` scripts live in
  `frontend/package.json`.
- **Infrastructure:** SQL Server 2022 Developer CU20 and nginx 1.27-alpine for TLS 1.3, HTTP/2,
  static files, and login rate limiting. Docker Compose adds one-shot `db-init` and `migrate`
  services with internal networks and volumes (`compose.yaml`). Image stages are in `Dockerfile`.
- **Storage and tooling:** A filesystem-backed evidence store tracks uploads as a JSON list of
  relative paths, and simulated SIS data lives in `simulated_sis/students.json`. Verification uses
  the Django test runner, `make` targets, `npm test`, and `scripts/smoke_test.sh`. Sessions rely on
  Django defaults with secure-cookie and proxy settings; there is no Redis, Celery, or cache
  service, and no CI workflow is configured.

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
