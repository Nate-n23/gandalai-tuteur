# Tuteur GANDAL (RAG tuteur, sous-cellule IA)

L'étudiant dépose son cours (PDF, PowerPoint, Word ou texte) et pose ses questions. Le tuteur répond uniquement à partir de ce cours et cite les pages ; un clic sur une page affiche l'extrait utilisé. Chaque étudiant ne voit que ses propres cours. Tout tourne sur la VM : Ollama pour les modèles, Qdrant embarqué pour la recherche, aucun service extérieur.

Le tuteur comprend les questions de suivi (« et l'étape suivante ? »). Il rédige une réponse à la fois et indique aux autres étudiants combien de questions passent avant la leur ; un bouton « Arrêter » coupe une réponse trop longue. Les renvois vers des pages qu'il n'a pas consultées sont retirés, et une réponse sans aucune page citée est signalée.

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
| Les étudiants attendent longtemps leur tour | Voir la file : `curl -s http://127.0.0.1:8001/api/health` (`answers`). Passer à un modèle plus petit, ou à `MAX_PARALLEL_ANSWERS=2` avec une carte graphique |
| Un étudiant a oublié son mot de passe | `.venv/bin/python -m app.admin mot-de-passe <nom>` |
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
- **Questions simultanées.** Le tuteur rédige `MAX_PARALLEL_ANSWERS` réponses à la fois (1 par défaut, le bon choix sans carte graphique) ; les autres questions attendent et l'étudiant voit sa place. Chaque étudiant n'a qu'une question en cours à la fois, et 40 par heure au plus (`MAX_QUESTIONS_PER_HOUR`). Avec une carte graphique, passer à 2 et régler Ollama en conséquence : `sudo systemctl edit ollama`, ajouter `Environment="OLLAMA_NUM_PARALLEL=2"`, puis `sudo systemctl restart ollama`.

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
.venv/bin/pytest -q                        # 18 tests, sans aucun modèle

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

Pour voir la file d'attente et le bouton « Arrêter », ralentissez le faux serveur (`FAKE_OLLAMA_DELAY=0.3`) et posez une question depuis deux comptes. `FAKE_OLLAMA_BAD_CITE=1` lui fait citer une page inventée, pour voir le contrôle des citations.

## Commandes utiles sur la VM

| Besoin | Commande |
| --- | --- |
| État du service | `systemctl status gandal-tuteur` |
| Journal en direct | `journalctl -u gandal-tuteur -f` |
| Redémarrer | `sudo systemctl restart gandal-tuteur` |
| État des modèles | `curl -s http://127.0.0.1:8001/api/health` |
| Mettre à jour le code | `git pull && .venv/bin/pip install -r requirements.txt && sudo ./deploy/install.sh` |
| Liste des comptes | `.venv/bin/python -m app.admin utilisateurs` |
| Chiffres d'usage (comptes, questions, temps de réponse) | `.venv/bin/python -m app.admin statistiques --jours 7` |
| Nouveau mot de passe pour un étudiant | `.venv/bin/python -m app.admin mot-de-passe <nom>` |
| Supprimer un compte et ses cours | `sudo systemctl stop gandal-tuteur`, puis `.venv/bin/python -m app.admin supprimer-utilisateur <nom>`, puis `sudo systemctl start gandal-tuteur` |
| Sauvegarder tout de suite | `.venv/bin/python -m app.admin sauvegarder` |

## Sauvegardes

`install.sh` programme une sauvegarde chaque nuit à 2 h 30 (`systemctl list-timers gandal-tuteur-sauvegarde.timer`). Elle contient la base SQLite (comptes, cours, historique) et les fichiers déposés, dans `sauvegardes/` (ou `BACKUP_DIR`). Les 7 dernières sont gardées (`BACKUPS_TO_KEEP`). Elles restent sur la VM : copiez-les régulièrement ailleurs, par exemple `scp <utilisateur>@192.168.123.220:~/gandal-rag-tuteur/sauvegardes/*.tar.gz .` depuis un PC.

Pour restaurer :

```bash
sudo systemctl stop gandal-tuteur
.venv/bin/python -m app.admin restaurer sauvegardes/tuteur-AAAAMMJJ-HHMMSS.tar.gz
sudo systemctl start gandal-tuteur
```

Les données actuelles sont mises de côté (`data.avant-restauration-…`), pas effacées. Les vecteurs ne font pas partie de la sauvegarde : au redémarrage, le tuteur relit chaque cours, qui repasse « En attente » puis « Prêt ».

## Évaluer la qualité des réponses

Le script d'évaluation pose une liste de questions dont on connaît la page de réponse, et mesure ce qui compte pour le rapport :

- **rappel** : la bonne page est-elle parmi les passages retrouvés ?
- **fidélité** : la réponse cite-t-elle la bonne page ?
- **refus** : le tuteur dit-il « je ne trouve pas » aux questions hors cours, et seulement à elles ?
- **temps** de réponse et temps avant le premier mot, temps de lecture de chaque cours.

Préparez un fichier CSV (LibreOffice ou Excel, séparateur `;`), sur le modèle de `evaluation/exemple.csv` :

```
cours;question;pages
cours/introduction-aws.pdf;Qu'est-ce qu'une région AWS ?;12
cours/introduction-aws.pdf;À quoi sert le service S3 ?;23, 24
cours/introduction-aws.pdf;Comment préparer un bon ndolé ?;hors
```

La colonne `cours` donne le chemin du fichier, relatif au CSV. `pages` donne la ou les pages de la réponse, ou `hors` pour une question sans rapport avec le cours (prévoir 3 ou 4 questions de ce type). Visez 20 à 30 questions par cours, écrites en lisant le cours. Puis :

```bash
.venv/bin/python -m app.evaluation evaluation/mes_questions.csv
.venv/bin/python -m app.evaluation evaluation/mes_questions.csv --modele qwen3:1.7b   # comparer deux modèles
```

L'évaluation tourne à part (dossier temporaire, compte à part) : elle ne touche pas aux données des étudiants et peut tourner pendant que le tuteur est en ligne. Elle utilise le même Ollama : la lancer plutôt quand personne ne s'en sert. Le rapport (`evaluation/resultats/evaluation-….md`) se lit tel quel et peut aller dans le rapport de la sous-cellule ; le `.csv` à côté donne chaque réponse.

## Scénario de démonstration (5 minutes)

1. Ouvrir l'adresse du tuteur, créer un compte.
2. Déposer un vrai cours PDF (à défaut, `tests/cours_exemple_routage.pdf`, 4 pages sur le routage IP). Pour ne pas attendre devant le jury, déposez-le une heure avant : il reste prêt.
3. Poser deux questions dont la réponse est dans le cours, puis cliquer sur une page citée pour montrer l'extrait.
4. Poser une question de suivi (« et ensuite ? ») : le tuteur comprend de quoi on parle.
5. Poser une question sans rapport avec le cours : le tuteur répond qu'il ne trouve pas l'information.
6. Se connecter avec un second compte : les cours du premier n'apparaissent pas.

## Organisation du code

```
app/
  main.py      API (FastAPI) et service de l'interface
  answering.py file d'attente des réponses (une rédaction à la fois par défaut)
  ingest.py    traitement des cours en arrière-plan, un à la fois
  extract.py   lecture PDF (par page), PowerPoint (par diapo), Word et texte (par partie)
  chunking.py  découpage en passages d'environ une demi-page
  llm.py       client Ollama : vecteurs et réponses en flux continu
  store.py     Qdrant : un espace filtré par étudiant et par cours
  rag.py       consigne donnée au modèle, questions de suivi, contrôle des citations
  db.py        SQLite : comptes, sessions, cours, historique
  auth.py      mots de passe (scrypt) et jetons de session
  admin.py     commandes d'administration : comptes, statistiques, sauvegarde, restauration
  evaluation.py  évaluation sur un jeu de questions (rappel, fidélité, refus, temps)
web/           interface (HTML, CSS, JS sans dépendance externe), charte graphique GANDAL v3
deploy/        script d'installation Debian 13, service systemd et sauvegarde quotidienne
scripts/       vérification de la VM et test de bout en bout
evaluation/    jeux de questions (exemple.csv) et rapports d'évaluation (resultats/)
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
| POST | `/api/courses/{id}/ask` | question (`{"question": "…", "with_history": true}`) ; réponse en flux `text/event-stream` |
| POST | `/api/courses/{id}/stop` | arrête la question en cours de l'étudiant sur ce cours |

Toutes les routes sauf `health`, `config` et la connexion demandent l'en-tête `Authorization: Bearer <jeton>`.

Événements de `/ask`, dans l'ordre : `sources` (passages retrouvés), `queue` (`{"ahead": n}`, questions qui passent avant, tant qu'on attend), `writing` (début de la rédaction), `token` (morceaux de réponse), `replace` (réponse complète après retrait des renvois invalides, si besoin), puis `done` (`cited`, `refusal`, `removed_citations`, `duration_ms`, `first_token_ms`), `stopped` ou `error`. Pendant l'attente, le serveur envoie un commentaire SSE toutes les 3 secondes. Codes d'erreur : 409 si une question de l'étudiant est déjà en cours, 429 si le quota horaire est atteint.

## Limites de cette version

- Pas de lecture des scans (OCR) : un PDF sans texte est refusé avec un message clair. Prévu avec Docling en version 2.
- Comptes locaux au tuteur : le branchement sur l'IAM de GANDAL (Keycloak) reste à faire.
- Recherche par le sens seulement. La recherche par mots exacts et le reclassement des passages sont prévus en version 2, si les mesures le justifient.
- Qdrant embarqué n'accepte qu'un seul processus. Pour plusieurs instances, indiquer un serveur Qdrant dans `QDRANT_URL`.
- Service autonome sur sa VM : il n'est pas encore appelé par GANDAL-AI.
- La file d'attente ne voit que les questions du tuteur : si le RAG navigation interroge le même Ollama au même moment, les deux se partagent la machine.

## Lien avec le lot A

Le lot A (paquet `service/tuteur/` pour GANDAL-AI, routes `/tuteur`, mode démo) posait le contrat d'API et simulait la lecture des cours et les réponses. Ce dépôt fait le vrai travail (lecture, recherche, réponse) et ajoute l'interface, dans un service autonome.

L'état de l'art AI1 prévoit que le tuteur vive dans GANDAL-AI, le service de l'assistant de navigation, avec un index de cours séparé et les modèles servis par LiteLLM et Ollama. Cette version est autonome pour tenir l'échéance de novembre. L'intégration reste à faire : mettre la lecture, la recherche et la réponse de ce dépôt dans le paquet `service/tuteur/` du lot A, et faire passer les appels aux modèles par LiteLLM si la sous-cellule l'impose.
