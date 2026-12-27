#!/usr/bin/env bash
# Switch only the public UniMind.ai upstream between pre-warmed Daphne processes.
# Start the candidate on loopback port 18001 with the same DB, cache and environment.
# Switch back to 8001 after updating and warming the primary. Neither process is stopped here.
set -euo pipefail

case "${1:-}" in
    18001) old=8001 ;;
    8001) old=18001 ;;
    *) echo "Usage: $0 8001|18001 BUILD_ID" >&2; exit 2 ;;
esac
port=$1
export EXPECTED_BUILD="${2:?Provide target UNIMIND_BUILD_ID as second argument}"
conf=$(realpath /etc/nginx/sites-enabled/unimind-ai.com.conf)
exec 8>/run/lock/unimind-daphne-switch.lock
flock -n 8

healthy() {
    curl -fsS --max-time 5 -H 'Host: unimind-ai.com' -H 'X-Forwarded-Proto: https' "$@" |
        python3 -c 'import json, os, sys
s = json.load(sys.stdin)
sys.exit(0 if s.get("build") == os.environ["EXPECTED_BUILD"] and s.get("status") == "ok" and s.get("database") is True and s.get("cache") is True else 1)'
}

healthy "http://127.0.0.1:$port/health/"
test "$(head -n 1 "$conf")" = 'upstream daphne {'
test "$(sed -n '2p' "$conf")" = "    server 127.0.0.1:$old;"
backup=$(mktemp /run/unimind-nginx.XXXXXX)
cp -p "$conf" "$backup"
rollback() {
    cp -p "$backup" "$conf"
    nginx -t && systemctl reload nginx
    echo "Restored port $old. Keep both processes running until connections drain." >&2
}
trap rollback EXIT
trap 'exit 1' INT TERM
sed -i "2s/:$old;/:$port;/" "$conf"
test "$(sed -n '2p' "$conf")" = "    server 127.0.0.1:$port;"
nginx -t
systemctl reload nginx
sleep 1
healthy --resolve unimind-ai.com:443:127.0.0.1 https://unimind-ai.com/health/
healthy "http://127.0.0.1:$port/health/"
trap - EXIT INT TERM
unlink "$backup"

# Old workers keep established SSE requests. A drain timeout must never kill a live turn.
echo "Public upstream switched to $port. Waiting for connections on $old."
for ((i=0; i<330; i++)); do
    connections=$(ss -Htn state established "( sport = :$old )")
    if [[ -z "$connections" ]]; then
        echo "No established connections on $old."
        exit 0
    fi
    sleep 2
done
echo "Port $old is still in use. Leave the old process running." >&2
exit 3
