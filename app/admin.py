"""Commandes d'administration du tuteur, à lancer sur la VM depuis le dossier du dépôt.

    .venv/bin/python -m app.admin utilisateurs
    .venv/bin/python -m app.admin statistiques [--jours 7]
    .venv/bin/python -m app.admin mot-de-passe NOM [--mot-de-passe NOUVEAU]
    .venv/bin/python -m app.admin supprimer-utilisateur NOM [--oui]      (service arrêté)
    .venv/bin/python -m app.admin sauvegarder [--dossier DOSSIER]
    .venv/bin/python -m app.admin restaurer ARCHIVE [--oui]               (service arrêté)

La sauvegarde contient la base SQLite (comptes, cours, historique) et les fichiers déposés.
Les vecteurs ne sont pas sauvegardés : après une restauration, le service relit les cours.
"""
import argparse
import secrets
import shutil
import sqlite3
import statistics
import sys
import tarfile
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .auth import check_password, hash_password
from .config import Settings
from .db import Database

SERVICE_STOPPED_HINT = "Arrêtez d'abord le tuteur : sudo systemctl stop gandal-tuteur (puis start après)."
ARCHIVE_PREFIX = "tuteur-"


def when(ts: float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M") if ts else "—"


def secs(value: float) -> str:
    return f"{value:.1f} s".replace(".", ",")


def confirm(question: str, yes: bool) -> bool:
    if yes:
        return True
    return input(f"{question} Tapez « oui » pour confirmer : ").strip().lower() == "oui"


def open_store(settings: Settings):
    """Ouvre la base vectorielle ; en mode embarqué, échoue si le service tourne."""
    from .store import VectorStore

    try:
        return VectorStore(settings)
    except RuntimeError as exc:
        raise SystemExit(f"La base vectorielle est utilisée par le service en marche. {SERVICE_STOPPED_HINT}") from exc


def new_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


# --- commandes -----------------------------------------------------------------
def cmd_users(settings: Settings, args) -> int:
    users = Database(settings.db_path).list_users()
    if not users:
        print("Aucun compte.")
        return 0
    print(f"{'Nom':<24} {'Créé le':<17} {'Cours':>5} {'Questions':>9}  Dernière activité")
    for u in users:
        print(f"{u['username']:<24} {when(u['created_at']):<17} {u['courses']:>5} {u['questions']:>9}  "
              f"{when(u['last_activity'])}")
    print(f"\n{len(users)} compte(s).")
    return 0


def cmd_stats(settings: Settings, args) -> int:
    s = Database(settings.db_path).stats(time.time() - args.jours * 86400)
    labels = {"ready": "prêts", "queued": "en attente", "processing": "en lecture", "error": "en erreur"}
    courses = ", ".join(f"{n} {labels.get(k, k)}" for k, n in sorted(s["courses"].items())) or "aucun"
    print(f"Comptes : {s['users']} (dont {s['active_users']} actifs sur {args.jours} jours)")
    print(f"Cours : {courses}")
    print(f"Questions : {s['questions']} au total, {s['questions_recent']} sur {args.jours} jours")
    print(f"Réponses arrêtées / en erreur sur {args.jours} jours : {s['stopped_recent']} / {s['errors_recent']}")
    d = [x / 1000 for x in s["durations_ms"]]
    if d:
        p90 = d[min(len(d) - 1, int(0.9 * len(d)))]
        print(f"Temps de réponse sur {args.jours} jours : médiane {secs(statistics.median(d))}, "
              f"9 sur 10 en moins de {secs(p90)}, maximum {secs(max(d))}")
    return 0


def cmd_password(settings: Settings, args) -> int:
    db = Database(settings.db_path)
    user = db.get_user_by_name(args.nom)
    if not user:
        raise SystemExit(f"Aucun compte « {args.nom} ».")
    password = args.mot_de_passe or new_password()
    problem = check_password(password)
    if problem:
        raise SystemExit(problem)
    db.set_password(user["id"], *hash_password(password))
    print(f"Nouveau mot de passe de {user['username']} : {password}")
    print("Ses sessions ouvertes sont fermées : il doit se reconnecter.")
    return 0


def cmd_delete_user(settings: Settings, args) -> int:
    db = Database(settings.db_path)
    user = db.get_user_by_name(args.nom)
    if not user:
        raise SystemExit(f"Aucun compte « {args.nom} ».")
    courses = db.list_courses(user["id"])
    if not confirm(f"Supprimer « {user['username']} », ses {len(courses)} cours et tout son historique ?", args.oui):
        print("Rien n'a été supprimé.")
        return 1
    store = open_store(settings)
    try:
        for c in courses:
            store.delete_course(user["id"], c["id"])
            (settings.uploads_dir / f"{c['id']}.{c['ext']}").unlink(missing_ok=True)
    finally:
        store.close()
    db.delete_user(user["id"])
    print(f"Compte « {user['username']} » supprimé avec {len(courses)} cours.")
    return 0


def cmd_backup(settings: Settings, args) -> int:
    dest_dir = (args.dossier or settings.backup_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    if not settings.db_path.exists():
        raise SystemExit(f"Pas de base à sauvegarder dans {settings.data_dir}.")
    archive = dest_dir / f"{ARCHIVE_PREFIX}{datetime.now().strftime('%Y%m%d-%H%M%S')}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        # Copie cohérente de SQLite, même pendant que le service écrit.
        copy = Path(tmp) / "tuteur.sqlite3"
        src = sqlite3.connect(str(settings.db_path))
        dst = sqlite3.connect(str(copy))
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        with tarfile.open(archive, "w:gz") as tar:
            tar.add(copy, arcname="tuteur.sqlite3")
            if settings.uploads_dir.exists():
                tar.add(settings.uploads_dir, arcname="uploads")
    size = archive.stat().st_size / 1048576
    print(f"Sauvegarde : {archive} ({size:.1f} Mo)")

    keep = settings.backups_to_keep
    old = sorted(dest_dir.glob(f"{ARCHIVE_PREFIX}*.tar.gz"))[:-keep] if keep > 0 else []
    for path in old:
        path.unlink()
    if old:
        print(f"{len(old)} ancienne(s) sauvegarde(s) supprimée(s) ; {settings.backups_to_keep} gardée(s).")
    return 0


def cmd_restore(settings: Settings, args) -> int:
    archive = args.archive.resolve()
    if not archive.exists():
        raise SystemExit(f"Archive introuvable : {archive}")
    with tarfile.open(archive, "r:gz") as tar:
        names = tar.getnames()
        if "tuteur.sqlite3" not in names:
            raise SystemExit("Cette archive n'est pas une sauvegarde du tuteur (tuteur.sqlite3 absent).")
        if not confirm(f"Remplacer les données de {settings.data_dir} par celles de {archive.name} ?", args.oui):
            print("Rien n'a été restauré.")
            return 1
        open_store(settings).close()  # vérifie que le service est arrêté
        data = settings.data_dir
        if data.exists() and any(data.iterdir()):
            kept = data.with_name(f"{data.name}.avant-restauration-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
            shutil.move(str(data), str(kept))
            print(f"Anciennes données mises de côté dans {kept}")
        data.mkdir(parents=True, exist_ok=True)
        tar.extractall(data, filter="data")
    db = Database(settings.db_path)
    courses = [c for c in db.all_courses() if c["status"] in ("ready", "processing", "queued")]
    for c in courses:
        db.update_course(c["id"], status="queued", progress=0)
    print(f"Restauration faite. {len(courses)} cours seront relus au prochain démarrage du service "
          "(sudo systemctl start gandal-tuteur) ; ils redeviennent « Prêt » un par un.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.admin", description="Administration du tuteur GANDAL.")
    sub = parser.add_subparsers(dest="commande", required=True)
    sub.add_parser("utilisateurs", help="liste des comptes").set_defaults(func=cmd_users)
    p = sub.add_parser("statistiques", help="chiffres d'usage")
    p.add_argument("--jours", type=int, default=7)
    p.set_defaults(func=cmd_stats)
    p = sub.add_parser("mot-de-passe", help="donne un nouveau mot de passe à un étudiant")
    p.add_argument("nom")
    p.add_argument("--mot-de-passe", help="mot de passe choisi (sinon il est tiré au hasard)")
    p.set_defaults(func=cmd_password)
    p = sub.add_parser("supprimer-utilisateur", help="supprime un compte et ses cours (service arrêté)")
    p.add_argument("nom")
    p.add_argument("--oui", action="store_true", help="ne pas demander de confirmation")
    p.set_defaults(func=cmd_delete_user)
    p = sub.add_parser("sauvegarder", help="sauvegarde la base et les cours déposés")
    p.add_argument("--dossier", type=Path, help="dossier de destination (sinon BACKUP_DIR)")
    p.set_defaults(func=cmd_backup)
    p = sub.add_parser("restaurer", help="remet une sauvegarde en place (service arrêté)")
    p.add_argument("archive", type=Path)
    p.add_argument("--oui", action="store_true", help="ne pas demander de confirmation")
    p.set_defaults(func=cmd_restore)
    args = parser.parse_args(argv)
    settings = Settings()
    settings.prepare_dirs()
    return args.func(settings, args)


if __name__ == "__main__":
    sys.exit(main())
