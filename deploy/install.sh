#!/usr/bin/env bash
# Installation du tuteur GANDAL sur Debian 13.
# À lancer depuis le dossier du dépôt cloné :  sudo ./deploy/install.sh
# Relançable sans risque : chaque étape vérifie ce qui est déjà en place.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE=gandal-tuteur
RUN_USER="${SUDO_USER:-root}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Lancez le script avec sudo : sudo ./deploy/install.sh"
  exit 1
fi

step() { printf '\n==> %s\n' "$*"; }

step "1/6 Paquets système"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv python3-pip curl ca-certificates zstd >/dev/null
python3 --version

step "2/6 Configuration (.env)"
cd "$REPO_DIR"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Fichier .env créé à partir de .env.example."
else
  echo "Fichier .env existant conservé."
fi
set -a; . ./.env; set +a
PORT="${PORT:-8001}"
CHAT_MODEL="${CHAT_MODEL:-qwen3:4b}"
EMBED_MODEL="${EMBED_MODEL:-bge-m3}"
OLLAMA_URL="${OLLAMA_URL:-http://127.0.0.1:11434}"
OLLAMA_HOSTPORT="${OLLAMA_URL#http://}"
echo "Port : $PORT · modèle de réponse : $CHAT_MODEL · modèle de vecteurs : $EMBED_MODEL"

step "3/6 Ollama (serveur de modèles)"
if command -v ollama >/dev/null 2>&1; then
  echo "Ollama est déjà installé : on le réutilise (il peut être partagé avec le RAG navigation)."
else
  curl -fsSL https://ollama.com/install.sh | sh
fi
systemctl enable --now ollama >/dev/null 2>&1 || true
for _ in $(seq 1 30); do curl -sf "$OLLAMA_URL/api/tags" >/dev/null && break; sleep 1; done
if ! curl -sf "$OLLAMA_URL/api/tags" >/dev/null; then
  echo "Ollama ne répond pas sur $OLLAMA_URL. Vérifiez : systemctl status ollama"
  exit 1
fi

step "4/6 Téléchargement des modèles (plusieurs Go, cela peut prendre du temps)"
OLLAMA_HOST="$OLLAMA_HOSTPORT" ollama pull "$EMBED_MODEL"
OLLAMA_HOST="$OLLAMA_HOSTPORT" ollama pull "$CHAT_MODEL"

step "5/6 Environnement Python"
chown -R "$RUN_USER": "$REPO_DIR"
sudo -u "$RUN_USER" python3 -m venv "$REPO_DIR/.venv"
sudo -u "$RUN_USER" "$REPO_DIR/.venv/bin/pip" install -q --upgrade pip
sudo -u "$RUN_USER" "$REPO_DIR/.venv/bin/pip" install -q -r "$REPO_DIR/requirements.txt"

step "6/6 Service systemd ($SERVICE)"
cat > "/etc/systemd/system/$SERVICE.service" <<EOF
[Unit]
Description=GANDAL - Tuteur de cours (RAG)
After=network-online.target ollama.service
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$REPO_DIR
EnvironmentFile=$REPO_DIR/.env
ExecStart=$REPO_DIR/.venv/bin/python -m app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

# Sauvegarde quotidienne de la base et des cours déposés (python -m app.admin sauvegarder).
cat > "/etc/systemd/system/$SERVICE-sauvegarde.service" <<EOF
[Unit]
Description=GANDAL - Sauvegarde du tuteur

[Service]
Type=oneshot
User=$RUN_USER
WorkingDirectory=$REPO_DIR
EnvironmentFile=$REPO_DIR/.env
ExecStart=$REPO_DIR/.venv/bin/python -m app.admin sauvegarder
EOF
cat > "/etc/systemd/system/$SERVICE-sauvegarde.timer" <<EOF
[Unit]
Description=Sauvegarde quotidienne du tuteur (2 h 30)

[Timer]
OnCalendar=*-*-* 02:30:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null 2>&1
systemctl enable --now "$SERVICE-sauvegarde.timer" >/dev/null 2>&1
systemctl restart "$SERVICE"

for _ in $(seq 1 30); do
  curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null && break
  sleep 1
done
if ! curl -sf "http://127.0.0.1:$PORT/api/health" >/dev/null; then
  echo "Le tuteur ne répond pas. Journal : journalctl -u $SERVICE -n 50 --no-pager"
  exit 1
fi

IP="$(hostname -I | awk '{print $1}')"
printf '\nLe tuteur est en ligne : http://%s:%s\n' "$IP" "$PORT"
echo "État des modèles : curl -s http://127.0.0.1:$PORT/api/health"
echo "Test complet     : ./scripts/smoke_test.sh"
echo "Sauvegardes      : chaque nuit à 2 h 30, dans ${BACKUP_DIR:-$REPO_DIR/sauvegardes}"
