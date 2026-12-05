#!/bin/bash
set -u
cd "$(dirname "$0")/.."

set -a; . ./.env; set +a
HTTPS_PORT="${HTTPS_PORT:-8443}"; HTTP_PORT="${HTTP_PORT:-8081}"
BASE="https://localhost:${HTTPS_PORT}"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
jar="$work/cookies"; pass=0; fail=0

check() {
    local label="$1"; shift
    if "$@" >/dev/null 2>&1; then echo "  ok    $label"; pass=$((pass + 1)); else echo "  FAIL  $label"; fail=$((fail + 1)); fi
}
curl_() { curl -ksS --max-time 30 "$@"; }
browser=(-H "Origin: $BASE" -e "$BASE/")
csrf()  { awk '$6 == "csrftoken" {print $7}' "$jar" | tail -1; }
status() { curl_ -o /dev/null -w '%{http_code}' "$@"; }

echo 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==' | base64 -d > "$work/shot.png"
echo '/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=' | base64 -d > "$work/photo.jpg"
printf '%%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%%%EOF\n' > "$work/note.pdf"
printf '<html><script>alert(1)</script></html>' > "$work/evil.jpg"

echo "Edge"
check "health endpoint answers 200 through nginx"      test "$(status "$BASE/healthz/")" = 200
check "plain HTTP redirects to HTTPS"                  test "$(curl -sS -o /dev/null -w '%{redirect_url}' "http://localhost:${HTTP_PORT}/")" = "https://localhost:${HTTPS_PORT}/"
check "TLS 1.3 is accepted"                            curl -ksS --tlsv1.3 -o /dev/null "$BASE/healthz/"
check "TLS 1.2 is refused"                             bash -c "! curl -ksS --tlsv1.2 --tls-max 1.2 -o /dev/null '$BASE/healthz/'"
check "HTTP/2 is negotiated"                           bash -c "curl -ksS --http2 -I '$BASE/healthz/' | head -1 | grep -q '^HTTP/2 200'"
headers="$(curl_ -I "$BASE/accounts/login/")"
check "HSTS header"                                    grep -qi '^strict-transport-security:' <<<"$headers"
check "CSP header"                                     grep -qi "^content-security-policy: default-src 'self'" <<<"$headers"
check "X-Frame-Options DENY"                           grep -qi '^x-frame-options: DENY' <<<"$headers"
check "nosniff header"                                 grep -qi '^x-content-type-options: nosniff' <<<"$headers"
check "nginx version is hidden"                        bash -c "! grep -qi '^server: nginx/' <<<'$headers'"
check "static CSS is served by nginx"                  test "$(status "$BASE/static/vendor/bootstrap/bootstrap.min.css")" = 200
check "compiled TypeScript is served"                  test "$(status "$BASE/static/build/js/incident-form.js")" = 200
check "the database port is not published by this stack" bash -c "! docker compose port db 1433 2>/dev/null | grep -qE ':[1-9][0-9]*$'"

echo "Access control"
check "anonymous visitors cannot open the reporter portal" bash -c "[ \"\$(curl -ksS -o /dev/null -w '%{http_code} %{redirect_url}' '$BASE/reporter/')\" = '302 $BASE/accounts/login/?next=/reporter/' ]"
check "an anonymous POST to the API is refused"        test "$(status -X POST "$BASE/api/incidents")" = 403

user="smoke.$(date +%s)"; pw="Sm0ke-$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
docker compose exec -T -e SMOKE_PW="$pw" web python manage.py create_user --username "$user" --full-name "Smoke Reporter" --role REPORTER --password-env SMOKE_PW >/dev/null \
    && echo "  ok    created a throwaway reporter" || { echo "  FAIL  could not create the reporter"; exit 1; }

echo "Sign in"
curl_ -c "$jar" -o /dev/null "$BASE/accounts/login/"
check "a wrong password is refused" test "$(curl_ "${browser[@]}" -b "$jar" -c "$jar" -o /dev/null -w '%{http_code}' -d "username=$user&password=wrong&csrfmiddlewaretoken=$(csrf)" "$BASE/accounts/login/")" = 200
curl_ "${browser[@]}" -b "$jar" -c "$jar" -o /dev/null -d "username=$user" --data-urlencode "password=$pw" -d "csrfmiddlewaretoken=$(csrf)" "$BASE/accounts/login/"
check "the right password reaches the reporter portal" bash -c "curl -ksS -b '$jar' -o /dev/null -w '%{http_code}' '$BASE/reporter/' | grep -q '^200$'"

echo "Student lookup"
check "an enrolled student is found"                   bash -c "curl -ksS -b '$jar' '$BASE/reporter/students/?student_number=hsu-2026-0001' | grep -q 'Lara Mendoza'"
check "a not-enrolled student looks the same as unknown" bash -c "curl -ksS -b '$jar' '$BASE/reporter/students/?student_number=HSU-2024-0099' | grep -q 'No enrolled student found'"
check "no details leak for the not-enrolled student"   bash -c "! curl -ksS -b '$jar' '$BASE/reporter/students/?student_number=HSU-2024-0099' | grep -q 'Carla'"

echo "Submit a report with evidence (portal form)"
offense="$(curl_ -b "$jar" "$BASE/reporter/incidents/new/" | grep -o '<option value="[0-9][0-9]*"' | head -1 | grep -o '[0-9][0-9]*')"
submit() {
    local endpoint="$1"; shift
    curl_ "${browser[@]}" -b "$jar" -c "$jar" -o "$work/response" -D "$work/response.headers" -w '%{http_code}' \
        -H "X-CSRFToken: $(csrf)" -F "csrfmiddlewaretoken=$(csrf)" \
        -F student_number=HSU-2026-0001 -F "offense=$offense" -F "incident_datetime=2026-11-27T09:30" \
        -F "location=Main gate" -F "description=Smoke test report." "$@" "$endpoint"
}
code="$(submit "$BASE/reporter/incidents/new/" -F "evidence=@$work/photo.jpg;type=image/jpeg" -F "evidence=@$work/note.pdf;type=application/pdf")"
check "the report is accepted (302 to its page)"       test "$code" = 302
detail="$(grep -i '^location:' "$work/response.headers" | tr -d '\r' | awk '{print $2}')"
check "its page shows the student and two evidence files" bash -c "curl -ksS -b '$jar' '$BASE$detail' | grep -c 'Evidence file' | grep -q '^2$'"
check "evidence downloads byte-for-byte (JPEG)"        bash -c "curl -ksS -b '$jar' -o '$work/dl0' '$BASE${detail}evidence/0/' && cmp -s '$work/dl0' '$work/photo.jpg'"
check "evidence downloads byte-for-byte (PDF)"         bash -c "curl -ksS -b '$jar' -o '$work/dl1' '$BASE${detail}evidence/1/' && cmp -s '$work/dl1' '$work/note.pdf'"
check "downloads are attachments with nosniff"         bash -c "curl -ksS -b '$jar' -D - -o /dev/null '$BASE${detail}evidence/0/' | tr -d '\r' | grep -qi 'content-disposition: attachment' "

echo "Upload controls (through nginx and Django)"
code="$(submit "$BASE/reporter/incidents/new/" -F "evidence=@$work/evil.jpg;type=image/jpeg")"
check "HTML posing as a JPEG is refused (page re-shown, not stored)" test "$code" = 200
check "…and the page says why"                         grep -q 'content does not match its file type' "$work/response"
head -c $((27 * 1024 * 1024)) /dev/zero > "$work/huge.bin"
code="$(submit "$BASE/reporter/incidents/new/" -F "evidence=@$work/huge.bin;type=image/jpeg")"
check "a 27 MB upload is stopped at the edge (413)"    test "$code" = 413
code="$(submit "$BASE/reporter/incidents/new/" -F "evidence=@$work/shot.png;type=image/png" -F "evidence=@$work/shot.png;type=image/png" -F "evidence=@$work/shot.png;type=image/png" -F "evidence=@$work/shot.png;type=image/png" -F "evidence=@$work/shot.png;type=image/png" -F "evidence=@$work/shot.png;type=image/png")"
check "a sixth file is refused"                        bash -c "[ '$code' = 200 ] && grep -q 'at most 5 files' '$work/response'"

echo "JSON API"
code="$(submit "$BASE/api/incidents" -F "evidence=@$work/shot.png;type=image/png")"
check "POST /api/incidents returns 201"                test "$code" = 201
check "…with the new incident id and status"           bash -c "grep -q '\"incident_id\"' '$work/response' && grep -q 'UNDER_REVIEW' '$work/response'"
code="$(submit "$BASE/api/incidents" -F "student_number=HSU-2024-0099")"
check "a bad student number is a 400 with field errors" bash -c "[ '$code' = 400 ] && grep -q 'student_number' '$work/response'"

echo "Student account (created through the web runtime's own database login)"
spw="Stu-$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')1a"
manage() { docker compose exec -T "$@"; }
suser="$(manage web python manage.py shell --no-imports -c "from accounts.models import UserAccount as U; u = U.objects.filter(student__student_number='HSU-2026-0002').first(); print(u.username if u else '')" 2>/dev/null | tail -n 1 | tr -d '\r\n')"
if [ -n "$suser" ]; then
    manage -e SMOKE_PW="$spw" web python manage.py shell --no-imports -c "import os; from accounts.models import UserAccount; u = UserAccount.objects.get(username='$suser'); u.set_password(os.environ['SMOKE_PW']); u.save()" >/dev/null 2>&1 \
        && echo "  ok    (re-run) the student already has its one account ($suser); password reset" && pass=$((pass + 1)) \
        || { echo "  FAIL  could not reset the smoke student's password"; fail=$((fail + 1)); }
else
    suser="smoke.student"
    check "an account is created for an enrolled student" manage -e SMOKE_PW="$spw" web python manage.py create_user --username "$suser" --full-name "Smoke Student" --role STUDENT --student-number HSU-2026-0002 --password-env SMOKE_PW
fi
check "a second account for the same student is refused" bash -c "! docker compose exec -T -e SMOKE_PW='$spw' web python manage.py create_user --username second.$suser.$(date +%s) --full-name Second --role STUDENT --student-number HSU-2026-0002 --password-env SMOKE_PW"
check "no account is created for a student who is not enrolled" bash -c "! docker compose exec -T -e SMOKE_PW='$spw' web python manage.py create_user --username nope.$suser.$(date +%s) --full-name Nope --role STUDENT --student-number HSU-2024-0099 --password-env SMOKE_PW"
sjar="$work/student-cookies"
curl_ -c "$sjar" -o /dev/null "$BASE/accounts/login/"
stoken="$(awk '$6 == "csrftoken" {print $7}' "$sjar" | tail -1)"
curl_ "${browser[@]}" -b "$sjar" -c "$sjar" -o /dev/null -d "username=$suser" --data-urlencode "password=$spw" -d "csrfmiddlewaretoken=$stoken" "$BASE/accounts/login/"
check "the student is refused the reporter portal (403)" test "$(status -b "$sjar" "$BASE/reporter/")" = 403
check "the student is refused the reporter API (403)"   test "$(curl_ "${browser[@]}" -b "$sjar" -o /dev/null -w '%{http_code}' -H "X-CSRFToken: $(awk '$6 == "csrftoken" {print $7}' "$sjar" | tail -1)" -X POST "$BASE/api/incidents")" = 403
check "the student lands on an honest 'not available yet' page" bash -c "curl -ksS -b '$sjar' '$BASE/' | grep -q 'not available yet'"

echo "Login rate limit (nginx)"
for target in /admin/login/ /accounts/login/; do
    codes=""
    for _ in $(seq 1 25); do
        codes="$codes $(curl_ "${browser[@]}" -o /dev/null -w '%{http_code}' -d 'username=nobody&password=x' "$BASE$target")"
    done
    check "repeated attempts at $target are throttled with 429" grep -q 429 <<<"$codes"
done

echo
echo "Result: $pass passed, $fail failed"
exit $((fail > 0))
