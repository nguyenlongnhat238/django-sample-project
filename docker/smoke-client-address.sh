#!/bin/sh
# Checks, against a running production stack, that the request limit follows the client
# address reported by the proxy in front of nginx, and that a client cannot forge it.
# Uses up the allowance of two documentation addresses (RFC 5737).
set -eu
base=${1:-http://localhost:8080}

ask() { # $1 = X-Forwarded-For as it arrives at nginx; prints the status code
  curl -s -m 10 -o /dev/null -w '%{http_code}' \
    -H 'X-Forwarded-Proto: https' -H "X-Forwarded-For: $1" -H 'Content-Type: application/json' \
    -d '{"email": "nobody@example.com"}' "$base/api/v1/auth/password/forgot"
}

expect() { # $1 = wanted code, $2 = header, $3 = what is being checked
  got=$(ask "$2")
  echo "$3: $2 -> $got"
  [ "$got" = "$1" ] || { echo "expected $1" >&2; exit 1; }
}

sent=0
while [ "$(ask 198.51.100.1)" = 200 ]; do
  sent=$((sent + 1))
  [ "$sent" -le 1000 ] || { echo "the limit was never reached" >&2; exit 1; }
done
echo "198.51.100.1 limited after $sent requests"

expect 429 198.51.100.1 "same client"
expect 200 198.51.100.2 "another client has its own allowance"
expect 429 "203.0.113.9, 198.51.100.1" "a forged leftmost value changes nothing"
expect 429 "203.0.113.10, 198.51.100.1, 10.0.0.5" "private proxies are skipped"
