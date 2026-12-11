#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
docker compose exec -T web python manage.py seed_demo_accounts
