#!/usr/bin/env bash
# Test rapide de bout en bout : compte, dépôt d'un petit cours, question, suppression.
# Usage : ./scripts/smoke_test.sh [http://127.0.0.1:8001]
set -euo pipefail
BASE="${1:-http://127.0.0.1:${PORT:-8001}}"
USER_NAME="test_$(date +%s)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
json() { python3 -c "import json,sys; print(json.load(sys.stdin)$1)"; }

echo "1. État du service"
curl -sf "$BASE/api/health" | python3 -m json.tool

echo "2. Création d'un compte de test ($USER_NAME)"
TOKEN="$(curl -sf -X POST "$BASE/api/auth/register" -H 'Content-Type: application/json' \
  -d "{\"username\":\"$USER_NAME\",\"password\":\"test-gandal\"}" | json "['token']")"
AUTH="Authorization: Bearer $TOKEN"

echo "3. Dépôt d'un petit cours"
cat > "$TMP/cours_test.md" <<'EOF'
Chapitre 1. Le protocole DNS.

Le DNS (Domain Name System) traduit un nom de domaine, comme enspy.cm, en adresse IP. Un résolveur interroge d'abord un serveur racine, puis le serveur du domaine de premier niveau, puis le serveur faisant autorité pour le domaine. Les réponses sont gardées en cache pendant une durée appelée TTL.

Chapitre 2. Le protocole DHCP.

Le DHCP attribue automatiquement une adresse IP aux machines d'un réseau. L'échange se fait en quatre messages : DISCOVER, OFFER, REQUEST et ACK. Le serveur prête l'adresse pour une durée limitée, appelée bail.
EOF
COURSE="$(curl -sf -H "$AUTH" -F "file=@$TMP/cours_test.md" "$BASE/api/courses" | json "['id']")"
echo "   cours $COURSE"

echo "4. Attente du traitement"
for _ in $(seq 1 120); do
  STATUS="$(curl -sf -H "$AUTH" "$BASE/api/courses/$COURSE" | json "['status']")"
  [ "$STATUS" = "ready" ] && break
  if [ "$STATUS" = "error" ]; then curl -sf -H "$AUTH" "$BASE/api/courses/$COURSE" | json "['error']"; exit 1; fi
  sleep 2
done
echo "   état : $STATUS"
[ "$STATUS" = "ready" ] || { echo "Le cours n'est pas prêt après 4 minutes."; exit 1; }

echo "5. Question (réponse en direct)"
START=$(date +%s)
curl -sfN -X POST -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"question":"Combien de messages échange le DHCP et lesquels ?"}' \
  "$BASE/api/courses/$COURSE/ask" | python3 -c '
import json, sys
event = None
for line in sys.stdin:
    line = line.rstrip("\n")
    if line.startswith("event: "):
        event = line[7:]
    elif line.startswith("data: "):
        data = json.loads(line[6:])
        if event == "sources":
            print("   sources :", ", ".join(s["label"] for s in data))
        elif event == "token":
            print(data, end="", flush=True)
        elif event == "error":
            print("\nERREUR :", data["detail"]); sys.exit(1)
print()'
echo "   durée : $(( $(date +%s) - START )) s"

echo "6. Nettoyage"
curl -sf -X DELETE -H "$AUTH" "$BASE/api/courses/$COURSE" >/dev/null && echo "   cours de test supprimé"
echo "Test terminé avec succès."
