# Contexte pour Claude Code

Tuteur de cours de GANDAL (mini data center de l'ENSPY), axe « RAG tuteur » de la sous-cellule IA. Un étudiant dépose son cours, pose des questions, et reçoit des réponses tirées uniquement de ce cours, avec les pages citées.

## Cible de déploiement

- VM « RAG » partagée avec l'axe RAG navigation : Debian 13, Python 3.13, probablement sans carte graphique.
- Ollama local (port 11434) sert les deux axes. Modèles par défaut : `bge-m3` (vecteurs) et `qwen3:4b` (réponses).
- Le tuteur tourne en un seul processus (`python -m app`), sous systemd (`gandal-tuteur`). Port par défaut 8001.
- Les utilisateurs du campus n'ont pas forcément Internet : aucune ressource externe dans l'interface (polices et icônes sont dans `web/`).

## Commandes

- Tests : `.venv/bin/pytest -q` (aucun modèle nécessaire, un faux client est injecté).
- Lancer en local : `.venv/bin/python -m app`.
- Faux Ollama pour tester l'interface : `.venv/bin/python tests/fake_ollama.py 11999` puis `OLLAMA_URL=http://127.0.0.1:11999`.
- Test de bout en bout sur un serveur lancé : `./scripts/smoke_test.sh http://127.0.0.1:8001`.
- Installation sur la VM : `sudo ./deploy/install.sh` (relançable ; installe aussi la sauvegarde quotidienne).
- Évaluation : `.venv/bin/python -m app.evaluation evaluation/exemple.csv` (instance à part, dossier temporaire).
- Administration : `.venv/bin/python -m app.admin --help` (comptes, statistiques, sauvegarde, restauration).
- Faux Ollama lent ou qui invente une page : `FAKE_OLLAMA_DELAY=0.3`, `FAKE_OLLAMA_BAD_CITE=1`.

## Règles du code

- Configuration uniquement par variables d'environnement (`app/config.py`, `.env.example`). Une valeur vide vaut la valeur par défaut.
- Messages à l'utilisateur en français, en langage courant, qui disent quoi faire (pas de jargon technique dans l'interface).
- Isolation : toute lecture de cours passe par `own_course()` et toute recherche Qdrant filtre sur `user_id` et `course_id`.
- Qdrant embarqué n'est pas sûr entre fils d'exécution : tout accès passe par `VectorStore.lock`.
- Un cours à la fois dans la file de traitement (`IngestWorker`), pour ne pas saturer une VM sans GPU.
- Une réponse est rédigée par une tâche asyncio à part (`answer_job` dans `main.py`) qui écrit ses événements dans une file ; la réponse HTTP les relaie et envoie un commentaire SSE toutes les 3 s. Fermer la connexion ou appeler `/stop` annule la tâche, ce qui coupe la requête vers Ollama.
- `AnswerQueue` (`answering.py`) limite les rédactions simultanées (`MAX_PARALLEL_ANSWERS`). Une seule question en cours par étudiant.
- Les renvois de pages sont contrôlés par `check_citations` (`rag.py`) ; le motif `CITE_RE` doit rester identique à celui de `web/app.js`.
- Base SQLite : une colonne ajoutée se déclare dans `MIGRATIONS` (`db.py`), jamais en modifiant une table existante à la main.

## Charte graphique (GANDAL v3, promotion GI 2027)

- Polices Geist et Geist Mono (données techniques en mono). Corps 14/20, titres en semi-gras.
- Neutres bleutés, un seul bleu d'action `#3451E8`. La couleur ne sert qu'à dire quelque chose.
- Statuts : vert « Prêt », bleu « En cours », gris « En attente », rouge « Erreur », toujours avec un mot et une pastille.
- Grille de 4 px ; rayons 8 (boutons, champs), 12 (cartes), 16 (panneaux), 999 (puces).
- Icônes Lucide au trait de 1,75 px, toujours accompagnées d'un mot. Un seul bouton principal par écran. Focus clavier visible (anneau bleu de 3 px).
- Les variables sont dans `web/style.css` (`:root`).
