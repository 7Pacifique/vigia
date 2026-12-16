"""Le digest du matin et les alertes rares : quoi envoyer, et ne jamais l'envoyer deux fois."""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from collections.abc import Callable, Iterable
from html import escape as _escape
from pathlib import Path

from .base import iso, preference
from .lecture import sans_accents
from .telegram import TAILLE_MAX

JOURS_DIGEST = 7  # dates limites rappelées chaque matin
ECHEANCES_MAX = 5

# Une alerte doit rester rare, sinon on finit par ne plus la lire.
ALERTES_MAX = 3  # par 24 heures
JOURS_ALERTE = 2
NOTE_LIMITE = 8
SOURCES_EXPLOSION = 4  # sources différentes en 24 heures
NOTE_EXPLOSION = 7
NOTE_MOT = 3

MOIS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
JOURS = "Lundi Mardi Mercredi Jeudi Vendredi Samedi Dimanche".split()


class PasEncorePret(Exception):
    """L'essentiel du jour n'est pas écrit."""


def lire_mots(fichier: str | Path) -> list[str]:
    """Les mots suivis : un par ligne, # pour un commentaire."""
    chemin = Path(fichier)
    if not chemin.exists():
        return []
    lignes = (x.split("#")[0].strip() for x in chemin.read_text(encoding="utf-8-sig").splitlines())
    return [x for x in lignes if x]


# --- Digest ---

def digest(con: sqlite3.Connection, maintenant: dt.datetime, envoyer: Callable[[str], None]) -> int:
    """Envoie le digest du jour, en une ou plusieurs parties. Renvoie le nombre de messages partis."""
    if digest_parti(con, maintenant):
        return 0
    partis = 0
    for n, texte in enumerate(ecrire_digest(con, maintenant), 1):
        cle = f"digest:{maintenant.date().isoformat()}:{n}"
        if not con.execute("SELECT 1 FROM envois WHERE cle = ?", (cle,)).fetchone():
            envoyer(texte)
            _noter(con, [cle], maintenant)
            partis += 1
    _noter(con, [f"digest:{maintenant.date().isoformat()}:fini"], maintenant)
    return partis


def digest_parti(con: sqlite3.Connection, maintenant: dt.datetime) -> bool:
    return bool(con.execute("SELECT 1 FROM envois WHERE cle = ?", (f"digest:{maintenant.date().isoformat()}:fini",)).fetchone())


def ecrire_digest(con: sqlite3.Connection, maintenant: dt.datetime) -> list[str]:
    jour, ici = maintenant.date().isoformat(), maintenant.astimezone().date()
    sujets = _selection(con, jour, "essentiel")
    if not sujets:
        raise PasEncorePret("L'essentiel du jour n'est pas écrit. Lancer : python -m vigia essentiel")
    blocs = [f"<b>{JOURS[ici.weekday()]} {_date(ici)}</b>\nL'essentiel du jour"]
    for x in sujets:
        blocs.append(f"<b>{_lien(con, x['groupe'], x['titre'])}</b>\n{escape(x['resume'])}\n<i>Pour toi : {escape(x['pourquoi'])}</i>")

    proches = con.execute(
        "SELECT groupe, titre, date_limite FROM tris WHERE note >= ? AND date_limite BETWEEN ? AND ? ORDER BY date_limite, note DESC LIMIT ?",
        (NOTE_LIMITE - 1, ici.isoformat(), (ici + dt.timedelta(days=JOURS_DIGEST)).isoformat(), ECHEANCES_MAX)).fetchall()
    if proches:
        blocs.append("<b>Dates limites proches</b>\n" + "\n".join(
            f"• {_quand(x['date_limite'], ici)} : {_lien(con, x['groupe'], x['titre'])}" for x in proches))
    if explose := _selection(con, jour, "tendances"):
        blocs.append("<b>Ça explose partout</b>\n" + "\n".join(f"• {_lien(con, x['groupe'], x['titre'])}" for x in explose))
    return decouper(blocs)


def decouper(blocs: Iterable[str]) -> list[str]:
    """Réunit les blocs en messages assez courts, sans jamais couper un bloc (ni donc une balise)."""
    messages: list[str] = []
    for bloc in blocs:
        if messages and len(messages[-1]) + len(bloc) + 2 <= TAILLE_MAX:
            messages[-1] += "\n\n" + bloc
        else:
            messages.append(bloc)
    return messages


# --- Alertes ---

def alerter(con: sqlite3.Connection, mots: list[str], maintenant: dt.datetime, envoyer: Callable[[str], None]) -> int:
    """Envoie les alertes nouvelles, en un seul message. Renvoie leur nombre."""
    alertes = chercher_alertes(con, mots, maintenant)
    if alertes:
        envoyer("\n\n".join(texte for _, texte in alertes))
        _noter(con, [cle for cle, _ in alertes], maintenant)
    return len(alertes)


def chercher_alertes(con: sqlite3.Connection, mots: list[str], maintenant: dt.datetime) -> list[tuple[str, str]]:
    """Les alertes à envoyer (clé, texte), les plus pressantes d'abord."""
    ici, depuis = maintenant.astimezone().date(), iso(maintenant - dt.timedelta(hours=24))
    reste = ALERTES_MAX - con.execute("SELECT COUNT(*) FROM envois WHERE cle NOT LIKE 'digest:%' AND moment >= ?", (depuis,)).fetchone()[0]
    trouvees: dict[int, tuple[str, str]] = {}  # un sujet ne donne qu'une alerte

    def ajouter(prefixe: str, groupe: int, raison: str, titre: str) -> None:
        # Un sujet peut changer de groupe : on regarde tous ses articles.
        deja = con.execute("SELECT 1 FROM articles a JOIN envois v ON v.cle = ? || a.id WHERE a.groupe = ?", (prefixe, groupe)).fetchone()
        if groupe not in trouvees and not deja:
            trouvees[groupe] = (f"{prefixe}{groupe}", f"<b>{escape(raison)}</b>\n{_lien(con, groupe, titre)}")

    for x in con.execute("SELECT groupe, titre, date_limite FROM tris WHERE note >= ? AND date_limite BETWEEN ? AND ? ORDER BY date_limite, note DESC",
                         (NOTE_LIMITE, ici.isoformat(), (ici + dt.timedelta(days=JOURS_ALERTE)).isoformat())).fetchall():
        ajouter("limite:", x["groupe"], f"Date limite {_quand(x['date_limite'], ici).lower()}", x["titre"])

    # Ce que le digest a déjà montré n'a plus besoin d'une alerte.
    recents = con.execute(
        """SELECT a.groupe, MIN(a.titre) AS original, t.titre, t.note, COUNT(DISTINCT a.source) AS sources, MAX(a.vu_le) AS vu
           FROM articles a LEFT JOIN tris t ON t.groupe = a.groupe
           WHERE a.genre IN ('article', 'video', 'annonce') AND a.vu_le >= ? AND COALESCE(a.publie_le, a.vu_le) >= ?
             AND COALESCE(t.promo, 0) = 0 AND (t.date_limite IS NULL OR t.date_limite >= ?)
             AND a.groupe NOT IN (SELECT x.groupe FROM selections s JOIN articles x ON x.id = s.article WHERE s.rubrique = 'essentiel')
           GROUP BY a.groupe ORDER BY sources DESC, t.note DESC, a.groupe""",
        (depuis, iso(maintenant - dt.timedelta(hours=48)), ici.isoformat())).fetchall()
    motifs = [(m, re.compile(rf"(?<!\w){re.escape(sans_accents(m).lower())}[sx]?(?!\w)")) for m in mots]
    for x in recents:
        texte = sans_accents(f"{x['original']} \n {x['titre'] or ''}").lower()
        mot = next((m for m, motif in motifs if motif.search(texte)), None)
        if mot and (x["note"] is None or x["note"] >= NOTE_MOT):
            ajouter("alerte:", x["groupe"], f"Tu suis « {mot} »", x["titre"] or x["original"])
    for x in recents:
        if x["sources"] >= SOURCES_EXPLOSION and (x["note"] or 0) >= NOTE_EXPLOSION:
            ajouter("alerte:", x["groupe"], f"Repris par {x['sources']} sources en 24 heures", x["titre"])
    return list(trouvees.values())[:max(reste, 0)]


# --- Petits outils ---

def escape(texte: str) -> str:
    return _escape(texte, quote=False)


def _selection(con: sqlite3.Connection, jour: str, rubrique: str) -> list[sqlite3.Row]:
    return con.execute("SELECT a.groupe, s.titre, s.resume, s.pourquoi FROM selections s JOIN articles a ON a.id = s.article"
                       " WHERE s.jour = ? AND s.rubrique = ? ORDER BY s.rang", (jour, rubrique)).fetchall()


def _lien(con: sqlite3.Connection, groupe: int, titre: str) -> str:
    articles = sorted(con.execute("SELECT id, url, source FROM articles WHERE groupe = ?", (groupe,)), key=preference)
    url = next((x["url"] for x in articles if x["url"].startswith(("https://", "http://"))), None)
    return f'<a href="{_escape(url)}">{escape(titre)}</a>' if url else escape(titre)


def _noter(con: sqlite3.Connection, cles: list[str], maintenant: dt.datetime) -> None:
    with con:
        con.executemany("INSERT OR REPLACE INTO envois VALUES (?, ?)", [(c, iso(maintenant)) for c in cles])


def _date(jour: dt.date) -> str:
    return f"{'1er' if jour.day == 1 else jour.day} {MOIS[jour.month - 1]}"


def _quand(limite: str, ici: dt.date) -> str:
    n = (dt.date.fromisoformat(limite) - ici).days
    return "Aujourd'hui" if n <= 0 else "Demain" if n == 1 else f"Dans {n} jours"
