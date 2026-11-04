#!/usr/bin/env bash
# Premier coup d'œil sur la VM : système, droits, ressources, carte graphique, réseau, ports déjà pris.
echo "== Système";        . /etc/os-release 2>/dev/null && echo "$PRETTY_NAME"; uname -r
echo "== Utilisateur";    echo "$(whoami) · groupes : $(id -nG)"
if command -v sudo >/dev/null 2>&1; then echo "sudo présent"
else echo "sudo ABSENT : voir « Si ça bloque » dans le README"; fi
echo "== Python";         python3 --version 2>&1 || echo "python3 absent (l'installation l'ajoutera)"
echo "== Processeur";     nproc; grep -m1 "model name" /proc/cpuinfo | cut -d: -f2
echo "== Mémoire";        free -h | sed -n '1,2p'
echo "== Disque";         df -h / | tail -1
echo "== Carte graphique"
if command -v nvidia-smi >/dev/null 2>&1; then nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
elif lspci 2>/dev/null | grep -qi nvidia; then echo "Carte NVIDIA vue, mais pilote absent : les modèles tourneront sur le processeur."
else echo "Pas de carte graphique : les modèles tourneront sur le processeur (choisir qwen3:4b ou qwen3:1.7b)."; fi
echo "== Internet"
if command -v curl >/dev/null 2>&1; then
  curl -sI -m 5 https://ollama.com >/dev/null && echo "accès OK" || echo "pas d'accès à ollama.com"
else
  getent hosts ollama.com >/dev/null && echo "nom ollama.com résolu (curl absent, test complet impossible)" || echo "ollama.com introuvable : pas d'Internet ou pas de DNS"
fi
echo "== Ollama";         command -v ollama >/dev/null && ollama --version 2>&1 | tail -1 || echo "non installé"
echo "== Ports en écoute (8000, 8001, 8090, 11434)"
ss -ltnp 2>/dev/null | grep -E ':(8000|8001|8090|11434)\b' || echo "aucun"
echo "== Adresse IP";     hostname -I
