"""Échanger avec le dépôt privé, rangé dans le dossier data/.

Sa branche main garde ce que vous écrivez : profil, mots suivis, sources. Sa branche
veille ne garde que la dernière base, en un seul commit : versionner chaque collecte
ferait grossir le dépôt de plusieurs mégaoctets par jour.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

PERSONNELS = ("profil.md", "mots.txt", "sources.toml")
DISTANTE = "refs/remotes/origin/veille"


class ErreurSynchro(Exception):
    """L'échange n'a pas abouti ; la veille déjà sur ce PC reste lisible."""


def synchroniser(dossier: Path) -> bool:
    """Envoie vos réglages, puis récupère la dernière veille. Vrai si elle a changé."""
    if not (dossier / ".git").exists():
        return False  # pas de dépôt privé : Vigia marche seul sur ce PC
    _envoyer_reglages(dossier)
    _git(dossier, "fetch", "--quiet", "--depth=1", "origin", f"+refs/heads/veille:{DISTANTE}")
    version = _git(dossier, "rev-parse", DISTANTE).decode().strip()
    marque = dossier / ".git" / "vigia-version"
    if marque.exists() and marque.read_text() == version and (dossier / "vigia.db").exists():
        return False
    contenu = _git(dossier, "show", f"{DISTANTE}:vigia.db")
    if not contenu.startswith(b"SQLite format 3\0"):
        raise ErreurSynchro("La veille reçue est illisible ; l'ancienne est gardée.")
    provisoire = dossier / "vigia.db.nouveau"
    provisoire.write_bytes(contenu)
    _remplacer(provisoire, dossier / "vigia.db")
    marque.write_text(version)
    return True


def _envoyer_reglages(dossier: Path) -> None:
    presents = [f for f in PERSONNELS if (dossier / f).exists()]
    if presents and _git(dossier, "status", "--porcelain", "--", *presents):
        _git(dossier, "add", "--", *presents)
        _git(dossier, "commit", "--quiet", "-m", "Mettre à jour les réglages", "--", *presents)
    try:
        _git(dossier, "pull", "--quiet", "--rebase", "origin", "main")
    except ErreurSynchro:
        if (dossier / ".git" / "rebase-merge").exists():
            _git(dossier, "rebase", "--abort")
        raise
    if _git(dossier, "rev-list", "origin/main..HEAD"):
        _git(dossier, "push", "--quiet", "origin", "HEAD:main")


def _remplacer(source: Path, cible: Path) -> None:
    """Windows refuse de remplacer un fichier en cours de lecture : on réessaie un peu."""
    for essai in range(20):
        try:
            os.replace(source, cible)
            return
        except PermissionError:
            time.sleep(0.25)
    source.unlink(missing_ok=True)
    raise ErreurSynchro("La base est occupée ; nouvel essai au prochain passage.")


def _git(dossier: Path, *args: str) -> bytes:
    try:
        r = subprocess.run(
            ["git", "-C", str(dossier), *args], capture_output=True, timeout=180, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    except FileNotFoundError:
        raise ErreurSynchro("Git n'est pas installé.") from None
    except subprocess.TimeoutExpired:
        raise ErreurSynchro("GitHub ne répond pas.") from None
    if r.returncode:
        raise ErreurSynchro(f"Échange avec GitHub impossible ({args[0]}) : {r.stderr.decode(errors='replace').strip()[:300]}")
    return r.stdout
