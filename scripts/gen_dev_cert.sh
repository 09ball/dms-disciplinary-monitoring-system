#!/bin/sh
set -eu
dir="$(cd "$(dirname "$0")/.." && pwd)/docker/nginx/certs"
mkdir -p "$dir"
if [ -f "$dir/dev.crt" ]; then
    echo "Certificate already exists in $dir"
    exit 0
fi
docker run --rm --user "$(id -u):$(id -g)" -v "$dir:/certs" --entrypoint openssl alpine/openssl \
    req -x509 -newkey rsa:2048 -nodes -days 365 \
    -keyout /certs/dev.key -out /certs/dev.crt \
    -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
chmod 644 "$dir/dev.crt" "$dir/dev.key"
echo "Wrote $dir/dev.crt and dev.key (development only)."
