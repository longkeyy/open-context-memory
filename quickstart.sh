#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
docker compose up --build --wait memory
endpoint=$(docker compose port memory 8080)
case "$endpoint" in
  0.0.0.0:*) endpoint="127.0.0.1:${endpoint##*:}" ;;
esac
credentials=.quickstart.env
if [ ! -e "$credentials" ]; then
  token=$(docker compose exec -T memory python auth.py create demo quickstart local --role writer)
  (set -C
   exec > "$credentials"
   echo "export SURREAL_MEMORY_URL=http://$endpoint"
   echo "export SURREAL_MEMORY_CONTEXT_ID=quickstart"
   echo "export SURREAL_MEMORY_API_KEY=$token"
  )
fi
# Read only the generated token; never evaluate a local file as shell code here.
sed -n 's/^export SURREAL_MEMORY_API_KEY=//p' "$credentials" |
docker compose exec -T memory python -c '
import sys, httpx
token = sys.stdin.read().strip()
with httpx.Client(base_url="http://127.0.0.1:8080/api/v1/quickstart/",
                  headers={"Authorization": "Bearer " + token}, trust_env=False) as api:
    note = "The launch codename is Kingfisher."
    def recall():
        response = api.post("query", json={"query": "Kingfisher", "mode": "bm25"})
        response.raise_for_status()
        return any(h["text"] == note for h in response.json()["hits"])
    if not recall():
        api.post("facts", json={"text": note, "infer": "none"}).raise_for_status()
        if not recall():
            sys.exit("Recall failed")
    print("Recall OK:", note)
'
echo "REST http://$endpoint/api/v1/quickstart  MCP http://$endpoint/mcp"
echo "Load credentials with: . ./.quickstart.env"
