# Tuteur GANDAL (RAG tuteur, sous-cellule IA)

L'étudiant dépose son cours (PDF, PowerPoint, Word ou texte) et pose ses questions. Le tuteur répond uniquement à partir de ce cours et cite les pages ; un clic sur une page affiche l'extrait utilisé. Chaque étudiant ne voit que ses propres cours. Tout tourne sur la VM : Ollama pour les modèles, Qdrant embarqué pour la recherche, aucun service extérieur.

Auteurs : Nzieleu Ngnoulaye Magdiel Nathan et Mvogo Mvogo David Roland, sous-cellule IA (AI1), GANDAL GI27.

## Installer sur la VM RAG (Debian 13)

```bash
ssh <utilisateur>@192.168.123.220
sudo apt-get install -y git
git clone <URL-du-dépôt> ~/gandal-rag-tuteur
cd ~/gandal-rag-tuteur
./scripts/check_vm.sh             # ressources, carte graphique, ports déjà pris
cp .env.example .env && nano .env # au minimum : PORT et CHAT_MODEL
sudo ./deploy/install.sh          # Ollama, modèles, Python, service systemd
./scripts/smoke_test.sh           # test complet : compte, dépôt, question
```

Le tuteur est ensuite ouvert à l'adresse `http://192.168.123.220:8001` depuis un navigateur du réseau GANDAL. Il redémarre seul avec la VM.

Le script d'installation peut être relancé sans risque : il garde le `.env`, réutilise Ollama s'il est déjà installé et ne retélécharge pas les modèles présents.

Sans dépôt Git accessible depuis la VM, copiez l'archive depuis votre PC : `scp gandal-rag-tuteur.zip <utilisateur>@192.168.123.220:~`, puis sur la VM `sudo apt-get install -y unzip && unzip gandal-rag-tuteur.zip && cd gandal-rag-tuteur`.

## Si ça bloque

| Problème | Que faire |
| --- | --- |
| `sudo` introuvable ou refusé | `su -` (mot de passe root de la VM), puis `apt-get install -y sudo && usermod -aG sudo <utilisateur>`. Se déconnecter et se reconnecter |
| SSH ne répond pas | Vérifier qu'on est sur le réseau GANDAL. Sinon, ouvrir la console de la VM dans Xen Orchestra |
| Pas d'Internet sur la VM | L'installation ne peut pas télécharger Ollama ni les modèles. Demander l'accès à l'équipe VM, ou apporter un paquet hors ligne préparé sur un PC |
| Le port 8001 est déjà pris | Changer `PORT` dans `.env`, puis relancer `sudo ./deploy/install.sh` |
| Le tuteur ne démarre pas | `journalctl -u gandal-tuteur -n 50 --no-pager` |
| Bandeau « Le serveur de modèles (Ollama) ne répond pas » | `systemctl status ollama`, puis `sudo systemctl restart ollama`. Prévenir le RAG navigation avant : il l'utilise aussi |
| Bandeau « Le modèle … n'est pas installé » | `ollama pull <nom du modèle>` |
| Réponses trop lentes | Passer à `qwen3:1.7b` (section suivante) |
| Un cours reste longtemps « En cours » | Normal sur processeur pour un gros PDF. Suivre `journalctl -u gandal-tuteur -f` |

## Choisir le modèle de réponse

| Machine | `CHAT_MODEL` | Taille |
| --- | --- | --- |
| Sans carte graphique, 4 processeurs ou plus | `qwen3:4b` (par défaut) | 2,5 Go |
| Sans carte graphique, machine modeste | `qwen3:1.7b` | 1,4 Go |
| Carte graphique de 11 Go ou plus | `qwen3:8b` | 5,2 Go |

Mesurez la durée d'une réponse avec `./scripts/smoke_test.sh`. Si elle dépasse une minute, passez au modèle plus petit :

```bash
nano .env                                  # CHAT_MODEL=qwen3:1.7b
ollama pull qwen3:1.7b
sudo systemctl restart gandal-tuteur
```

Le modèle de vecteurs (`EMBED_MODEL=bge-m3`) ne doit pas changer une fois des cours déposés : les vecteurs déjà calculés ne seraient plus comparables. Pour en changer, il faut vider `data/` et redéposer les cours.

## Partage de la VM avec le RAG navigation

- **Ollama est partagé.** Un seul serveur sur le port 11434 sert les deux axes. Si l'équipe navigation l'a déjà installé, le script le réutilise.
- **Ports.** Le tuteur écoute sur 8001 par défaut. À caler avec Atchine et Nziko, puis à changer dans `.env` si besoin.
- **Questions simultanées.** Ollama traite les demandes en file. Pour régler le nombre de demandes traitées en parallèle : `sudo systemctl edit ollama`, ajouter `Environment="OLLAMA_NUM_PARALLEL=2"`, puis `sudo systemctl restart ollama`.

## Tester sur son PC avant d'aller sur la VM

Il faut Linux (ou WSL sous Windows) et Python 3.11 ou plus récent (`python3 --version`). Avec un Python plus ancien (Ubuntu 22.04 ou Pop!_OS 22.04 ont la 3.10), uv installe une version récente sans toucher au système :

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh     # puis ouvrir un nouveau terminal
uv venv --python 3.13 .venv && uv pip install -r requirements-dev.txt
```

Sinon :

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q                        # 8 tests, sans aucun modèle

# Avec Ollama installé sur le PC :
ollama pull bge-m3 && ollama pull qwen3:4b
cp .env.example .env
.venv/bin/python -m app                    # puis http://127.0.0.1:8001
```

Sans Ollama, un faux serveur donne des réponses factices pour tester l'interface :

```bash
.venv/bin/python tests/fake_ollama.py 11999 &
OLLAMA_URL=http://127.0.0.1:11999 .venv/bin/python -m app
```

## Commandes utiles sur la VM

| Besoin | Commande |
| --- | --- |
| État du service | `systemctl status gandal-tuteur` |
| Journal en direct | `journalctl -u gandal-tuteur -f` |
| Redémarrer | `sudo systemctl restart gandal-tuteur` |
| État des modèles | `curl -s http://127.0.0.1:8001/api/health` |
| Mettre à jour le code | `git pull && .venv/bin/pip install -r requirements.txt && sudo systemctl restart gandal-tuteur` |
| Sauvegarder les données | `tar czf tuteur-data-$(date +%F).tgz data/` (service arrêté) |

## Scénario de démonstration (5 minutes)

1. Ouvrir l'adresse du tuteur, créer un compte.
2. Déposer un vrai cours PDF (à défaut, `tests/cours_exemple_routage.pdf`, 4 pages sur le routage IP). Pour ne pas attendre devant le jury, déposez-le une heure avant : il reste prêt.
3. Poser deux questions dont la réponse est dans le cours, puis cliquer sur une page citée pour montrer l'extrait.
4. Poser une question sans rapport avec le cours : le tuteur répond qu'il ne trouve pas l'information.
5. Se connecter avec un second compte : les cours du premier n'apparaissent pas.

## Organisation du code

```
app/
  main.py      API (FastAPI) et service de l'interface
  ingest.py    traitement des cours en arrière-plan, un à la fois
  extract.py   lecture PDF (par page), PowerPoint (par diapo), Word et texte (par partie)
  chunking.py  découpage en passages d'environ une demi-page
  llm.py       client Ollama : vecteurs et réponses en flux continu
  store.py     Qdrant : un espace filtré par étudiant et par cours
  rag.py       consigne donnée au modèle et mise en forme des sources
  db.py        SQLite : comptes, sessions, cours, historique
  auth.py      mots de passe (scrypt) et jetons de session
web/           interface (HTML, CSS, JS sans dépendance externe), charte graphique GANDAL v3
deploy/        script d'installation Debian 13 et service systemd
scripts/       vérification de la VM et test de bout en bout
tests/         tests automatiques et faux serveur Ollama
```

## API

| Méthode | Route | Rôle |
| --- | --- | --- |
| GET | `/api/health` | état du service et des modèles |
| POST | `/api/auth/register`, `/api/auth/login` | compte, renvoie un jeton |
| GET | `/api/courses` | cours de l'étudiant connecté |
| POST | `/api/courses` | dépôt d'un fichier (`multipart`, champ `file`) |
| GET, DELETE | `/api/courses/{id}` | détail ou suppression |
| GET | `/api/courses/{id}/messages` | historique des questions |
| POST | `/api/courses/{id}/ask` | question ; réponse en flux (`text/event-stream` : `sources`, `token`, `done`, `error`) |

Toutes les routes sauf `health`, `config` et la connexion demandent l'en-tête `Authorization: Bearer <jeton>`.

## Limites de cette version

- Pas de lecture des scans (OCR) : un PDF sans texte est refusé avec un message clair. Prévu avec Docling en version 2.
- Comptes locaux au tuteur : le branchement sur l'IAM de GANDAL (Keycloak) reste à faire.
- Recherche par le sens seulement. La recherche par mots exacts et le reclassement des passages sont prévus en version 2, si les mesures le justifient.
- Qdrant embarqué n'accepte qu'un seul processus. Pour plusieurs instances, indiquer un serveur Qdrant dans `QDRANT_URL`.
- Service autonome sur sa VM : il n'est pas encore appelé par GANDAL-AI.

## Lien avec le lot A

Le lot A (paquet `service/tuteur/` pour GANDAL-AI, routes `/tuteur`, mode démo) posait le contrat d'API et simulait la lecture des cours et les réponses. Ce dépôt fait le vrai travail (lecture, recherche, réponse) et ajoute l'interface, dans un service autonome.

L'état de l'art AI1 prévoit que le tuteur vive dans GANDAL-AI, le service de l'assistant de navigation, avec un index de cours séparé et les modèles servis par LiteLLM et Ollama. Cette version est autonome pour tenir l'échéance de novembre. L'intégration reste à faire : mettre la lecture, la recherche et la réponse de ce dépôt dans le paquet `service/tuteur/` du lot A, et faire passer les appels aux modèles par LiteLLM si la sous-cellule l'impose.
