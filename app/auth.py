"""Comptes étudiants : mots de passe hachés (scrypt) et jetons de session."""
import hashlib
import hmac
import re
import secrets
import time

USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
MIN_PASSWORD = 6


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
    return digest.hex(), salt


def verify_password(password: str, pw_hash: str, salt: str) -> bool:
    candidate, _ = hash_password(password, salt)
    return hmac.compare_digest(candidate, pw_hash)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def check_username(username: str) -> str | None:
    if not USERNAME_RE.match(username or ""):
        return "Le nom d'utilisateur doit faire 3 à 32 caractères : lettres, chiffres, point, tiret ou tiret bas."
    return None


def check_password(password: str) -> str | None:
    if len(password or "") < MIN_PASSWORD:
        return f"Le mot de passe doit faire au moins {MIN_PASSWORD} caractères."
    return None


def session_expired(created_at: float, days: int) -> bool:
    return time.time() - created_at > days * 86400
