"""La base SQLite : articles, popularité, état des sources."""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path

from .collecte import Resultat
from .doublons import Fiche, regrouper
from .lecture import UTC

# Âge maximum d'un article à son arrivée, et durée pendant laquelle on peut le rattacher à un groupe.
JOURS = 7
JOURS_ANNONCE = 30
JOURS_ARCHIVES = 60  # ensuite, la base est allégée
# Ces éléments ne sont pas des articles : leur titre est un nom ou une recherche.
SANS_GROUPE = ("tendance", "depot")

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    theme TEXT NOT NULL,
    cle TEXT NOT NULL,
    genre TEXT NOT NULL,
    titre TEXT NOT NULL,
    url TEXT NOT NULL,
    extrait TEXT NOT NULL,
    editeur TEXT NOT NULL,
    publie_le TEXT,            -- absent quand la source ne donne pas de date
    vu_le TEXT NOT NULL,       -- première collecte où il est apparu
    groupe INTEGER,            -- id du premier article sur le même sujet
    UNIQUE (source, cle)
);
CREATE INDEX IF NOT EXISTS articles_groupe ON articles (groupe);
CREATE INDEX IF NOT EXISTS articles_vu ON articles (vu_le);

CREATE TABLE IF NOT EXISTS mesures (
    article INTEGER NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
    moment TEXT NOT NULL,
    valeur INTEGER NOT NULL,   -- vues, points, étoiles ou recherches
    PRIMARY KEY (article, moment)
) WITHOUT ROWID;

-- Ce que l'IA a dit de chaque sujet (un groupe d'articles).
CREATE TABLE IF NOT EXISTS tris (
    groupe INTEGER PRIMARY KEY,
    note INTEGER NOT NULL,     -- de 0 à 10, selon le profil
    promo INTEGER NOT NULL,
    titre TEXT NOT NULL,       -- en français
    type TEXT NOT NULL,        -- stage, emploi, bourse… ou catégorie d'un article
    date_limite TEXT,          -- annonces seulement, vérifiée dans le texte
    moment TEXT NOT NULL
);

-- L'essentiel du jour, et ce qui explose partout.
CREATE TABLE IF NOT EXISTS selections (
    jour TEXT NOT NULL,
    rubrique TEXT NOT NULL,    -- essentiel ou tendances
    rang INTEGER NOT NULL,
    article INTEGER NOT NULL REFERENCES articles (id),
    titre TEXT NOT NULL,
    resume TEXT NOT NULL,
    pourquoi TEXT NOT NULL,
    PRIMARY KEY (jour, rubrique, rang)
) WITHOUT ROWID;

-- Ce qui est parti sur Telegram, pour ne rien envoyer deux fois.
CREATE TABLE IF NOT EXISTS envois (
    cle TEXT PRIMARY KEY,      -- digest:jour:partie, limite:article ou alerte:article
    moment TEXT NOT NULL
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS etat_sources (
    source TEXT PRIMARY KEY,
    dernier_succes TEXT,
    echecs INTEGER NOT NULL DEFAULT 0,   -- échecs de suite
    erreur TEXT NOT NULL DEFAULT ''
);
"""


def ouvrir(fichier: str | Path) -> sqlite3.Connection:
    if str(fichier) != ":memory:":
        Path(fichier).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(fichier)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return con


def preference(x: sqlite3.Row) -> tuple:
    """Parmi les articles d'un sujet, celui à ouvrir d'abord : le média lui-même plutôt qu'un agrégateur."""
    return ("news.google.com" in x["url"], x["source"] == "Hacker News", x["id"])


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def enregistrer(con: sqlite3.Connection, resultats: list[Resultat], maintenant: dt.datetime) -> dict[str, int]:
    """Ajoute les nouveautés, note la popularité, regroupe. Renvoie le nombre de nouveautés par source."""
    moment, nouveautes = iso(maintenant), {}
    with con:  # tout ou rien
        for r in resultats:
            _noter_etat(con, r, moment)
            nouveautes[r.source.nom] = 0
            for a in r.articles:
                connu = con.execute("SELECT id FROM articles WHERE source = ? AND cle = ?", (r.source.nom, a.cle)).fetchone()
                if connu:
                    numero = connu["id"]
                else:
                    age = dt.timedelta(days=JOURS_ANNONCE if a.genre == "annonce" else JOURS)
                    if a.publie_le and maintenant - a.publie_le > age:
                        continue
                    numero = con.execute(
                        "INSERT INTO articles (source, theme, cle, genre, titre, url, extrait, editeur, publie_le, vu_le)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (r.source.nom, r.source.theme, a.cle, a.genre, a.titre, a.url, a.extrait, a.editeur,
                         iso(a.publie_le) if a.publie_le else None, moment),
                    ).lastrowid
                    nouveautes[r.source.nom] += 1
                if a.mesure is not None:
                    con.execute("INSERT OR REPLACE INTO mesures VALUES (?, ?, ?)", (numero, moment, a.mesure))
        _regrouper(con, maintenant)
    return nouveautes


def purger(con: sqlite3.Connection, maintenant: dt.datetime) -> int:
    """Allège la base : les vieux sujets sans intérêt disparaissent, les autres gardent un extrait court.

    Les annonces et les articles sans date restent : s'ils sont encore en ligne, les supprimer
    les ferait revenir comme des nouveautés.
    """
    vieux = iso(maintenant - dt.timedelta(days=JOURS_ARCHIVES))
    with con:
        n = con.execute(
            """DELETE FROM articles WHERE groupe IN (
                 SELECT a.groupe FROM articles a LEFT JOIN tris t ON t.groupe = a.groupe
                 GROUP BY a.groupe
                 HAVING MAX(a.vu_le) < ? AND MAX(a.genre = 'annonce') = 0 AND MAX(a.publie_le IS NULL AND a.genre <> 'tendance') = 0
                    AND COALESCE(MAX(t.note), 0) < 3)
               AND groupe NOT IN (SELECT x.groupe FROM selections s JOIN articles x ON x.id = s.article)""", (vieux,)).rowcount
        con.execute("DELETE FROM tris WHERE groupe NOT IN (SELECT groupe FROM articles)")
        con.execute("UPDATE articles SET extrait = SUBSTR(extrait, 1, 400) WHERE vu_le < ? AND LENGTH(extrait) > 400", (vieux,))
        con.execute("DELETE FROM mesures WHERE moment < ?", (iso(maintenant - dt.timedelta(days=JOURS_ANNONCE)),))
        con.execute("DELETE FROM envois WHERE moment < ?", (vieux,))
    con.execute("VACUUM")
    return n


def _noter_etat(con: sqlite3.Connection, r: Resultat, moment: str) -> None:
    if r.erreur:
        con.execute(
            "INSERT INTO etat_sources (source, echecs, erreur) VALUES (?, 1, ?)"
            " ON CONFLICT (source) DO UPDATE SET echecs = echecs + 1, erreur = excluded.erreur",
            (r.source.nom, r.erreur),
        )
    else:
        con.execute(
            "INSERT INTO etat_sources (source, dernier_succes) VALUES (?, ?)"
            " ON CONFLICT (source) DO UPDATE SET dernier_succes = excluded.dernier_succes, echecs = 0, erreur = ''",
            (r.source.nom, moment),
        )


def _regrouper(con: sqlite3.Connection, maintenant: dt.datetime) -> None:
    sans = ", ".join(f"'{g}'" for g in SANS_GROUPE)
    lignes = con.execute(
        f"SELECT id, titre, cle, source, genre, groupe FROM articles WHERE genre NOT IN ({sans})"
        " AND (groupe IS NULL OR vu_le >= CASE genre WHEN 'annonce' THEN ? ELSE ? END)"
        " ORDER BY COALESCE(publie_le, vu_le), id",
        (iso(maintenant - dt.timedelta(days=JOURS_ANNONCE)), iso(maintenant - dt.timedelta(days=JOURS))),
    )
    fiches = [Fiche(x["id"], x["titre"], x["cle"], x["source"], x["genre"] == "annonce", x["groupe"]) for x in lignes]
    con.executemany("UPDATE articles SET groupe = ? WHERE id = ?", [(g, i) for i, g in regrouper(fiches).items()])
    con.execute("UPDATE articles SET groupe = id WHERE groupe IS NULL")
