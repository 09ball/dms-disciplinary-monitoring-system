#!/usr/bin/env python3
import pathlib
import secrets
import sys

root = pathlib.Path(__file__).resolve().parent.parent
target = root / ".env"
if target.exists():
    sys.exit(".env already exists; not overwriting it.")


def sql_password() -> str:
    return "Aa1" + secrets.token_urlsafe(24)


generated = {
    "DJANGO_SECRET_KEY": secrets.token_urlsafe(50),
    "MSSQL_SA_PASSWORD": sql_password(),
    "DB_PASSWORD": sql_password(),
    "DB_MIGRATION_PASSWORD": sql_password(),
}
lines = []
for line in (root / ".env.example").read_text().splitlines():
    key, sep, value = line.partition("=")
    if sep and key in generated:
        line = f"{key}={generated[key]}"
    lines.append(line)
target.write_text("\n".join(lines) + "\n")
target.chmod(0o600)
print(f"Wrote {target} with generated secrets (mode 600).")
