"""Lire la veille pour l'afficher, et retenir ce qui est lu ou mis en favori.

Deux fichiers : la veille (vigia.db), ouverte en lecture seule car la collecte la remplace,
et perso.db, qui reste sur ce PC. Les états y sont rangés par adresse d'article : les
numéros, eux, changent si la base est reconstruite.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from .base import iso, preference
from .lecture import sans_accents

NOTE_LISTE = 3  # en dessous, l'IA juge le sujet hors de vos thèmes
NOTE_ACTUALITE = 5  # l'actualité générale est plus bavarde
NOTE_ECHEANCE = 5
JOURS_LISTE = 30
PAR_PAGE = 30
PAR_THEME_ACCUEIL = 3

PERSO = """
CREATE TABLE IF NOT EXISTS etats (
    url TEXT PRIMARY KEY,
    lu_le TEXT,
    favori_le TEXT
) WITHOUT ROWID;
"""

# Les sujets d'un thème. L'âge d'une annonce se compte depuis sa découverte.
MOMENT = "CASE a.genre WHEN 'annonce' THEN a.vu_le ELSE MIN(COALESCE(a.publie_le, a.vu_le), a.vu_le) END"


class VeilleAbsente(Exception):
    """Aucune collecte n'a encore été faite."""


class Consultation:
    def __init__(self, veille: str | Path, perso: str | Path):
        self.veille, self.perso = Path(veille), Path(perso)

    @contextmanager
    def _base(self) -> Iterator[sqlite3.Connection]:
        if not self.veille.exists():
            raise VeilleAbsente
        self.perso.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.perso, uri=True)
        try:
            con.row_factory = sqlite3.Row
            con.executescript(PERSO)
            con.create_function("plat", 1, lambda t: sans_accents(t or "").lower(), deterministic=True)
            con.execute("ATTACH ? AS veille", (f"{self.veille.resolve().as_uri()}?mode=ro",))
            with con:
                yield con
        finally:
            con.close()

    # --- Pages ---

    def accueil(self, maintenant: dt.datetime, jour: str | None = None) -> dict:
        with self._base() as con:
            jours = [x[0] for x in con.execute("SELECT DISTINCT jour FROM selections ORDER BY jour DESC")]
            jour = jour if jour in jours else (jours[0] if jours else None)
            essentiel = self._selection(con, jour, "essentiel")
            deja = {x["groupe"] for x in essentiel}
            return {
                "jour": jour,
                "jours": jours,
                "collecte_le": con.execute("SELECT MAX(dernier_succes) FROM etat_sources").fetchone()[0],
                "en_panne": [x[0] for x in con.execute("SELECT source FROM etat_sources WHERE echecs >= 3 ORDER BY source")],
                "essentiel": essentiel,
                "tendances": self._selection(con, jour, "tendances"),
                "echeances": self._echeances(con, maintenant),
                "themes": {t: [x for x in self._theme(con, t, maintenant, None, False, PAR_THEME_ACCUEIL + len(deja), 0)
                               if x["groupe"] not in deja][:PAR_THEME_ACCUEIL]
                           for t in ("ia", "creation", "opportunites", "dev", "afrique", "business")},
            }

    def theme(self, theme: str, maintenant: dt.datetime, type_: str | None = None, non_lus: bool = False, debut: int = 0) -> dict:
        with self._base() as con:
            # Un de plus que la page : c'est ainsi qu'on sait s'il y a une suite.
            sujets = self._theme(con, theme, maintenant, type_, non_lus, PAR_PAGE + 1, debut)
            return {"sujets": sujets[:PAR_PAGE], "suite": len(sujets) > PAR_PAGE}

    def echeances(self, maintenant: dt.datetime) -> list[dict]:
        with self._base() as con:
            return self._echeances(con, maintenant)

    def favoris(self) -> list[dict]:
        with self._base() as con:
            return self._fiches(con, [x[0] for x in con.execute(
                "SELECT a.groupe FROM etats e JOIN articles a ON a.url = e.url WHERE e.favori_le IS NOT NULL"
                " GROUP BY a.groupe ORDER BY MAX(e.favori_le) DESC")])

    def chercher(self, texte: str, debut: int = 0) -> dict:
        mots = [m.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") for m in sans_accents(texte).lower().split()][:8]
        if not mots:
            return {"sujets": [], "suite": False}
        ou = " AND ".join("plat(a.titre || ' ' || COALESCE(t.titre, '') || ' ' || a.source || ' ' || a.extrait) LIKE ? ESCAPE '\\'" for _ in mots)
        with self._base() as con:
            groupes = [x[0] for x in con.execute(
                f"SELECT a.groupe FROM articles a LEFT JOIN tris t ON t.groupe = a.groupe WHERE a.genre <> 'tendance' AND {ou}"
                f" GROUP BY a.groupe ORDER BY MAX({MOMENT}) DESC, a.groupe DESC LIMIT ? OFFSET ?",
                (*(f"%{m}%" for m in mots), PAR_PAGE + 1, debut))]
            return {"sujets": self._fiches(con, groupes[:PAR_PAGE]), "suite": len(groupes) > PAR_PAGE}

    # --- Lus et favoris ---

    def marquer(self, article: int, maintenant: dt.datetime, lu: bool | None = None, favori: bool | None = None) -> dict | None:
        """Change l'état d'un sujet, donc de tous les articles qui le racontent."""
        with self._base() as con:
            ligne = con.execute("SELECT groupe FROM articles WHERE id = ?", (article,)).fetchone()
            if not ligne:
                return None
            urls = [x[0] for x in con.execute("SELECT DISTINCT url FROM articles WHERE groupe = ?", (ligne["groupe"],))]
            for colonne, valeur in (("lu_le", lu), ("favori_le", favori)):
                if valeur is not None:
                    con.executemany(
                        f"INSERT INTO etats (url, {colonne}) VALUES (?, ?) ON CONFLICT (url) DO UPDATE SET {colonne} = excluded.{colonne}",
                        [(u, iso(maintenant) if valeur else None) for u in urls])
            return self._fiches(con, [ligne["groupe"]])[0]

    # --- Requêtes ---

    def _selection(self, con: sqlite3.Connection, jour: str | None, rubrique: str) -> list[dict]:
        lignes = con.execute(
            "SELECT a.groupe, s.titre, s.resume, s.pourquoi FROM selections s JOIN articles a ON a.id = s.article"
            " WHERE s.jour = ? AND s.rubrique = ? ORDER BY s.rang", (jour, rubrique)).fetchall()
        fiches = {f["groupe"]: f for f in self._fiches(con, [x["groupe"] for x in lignes])}
        return [{**fiches[x["groupe"]], "titre": x["titre"], "resume": x["resume"], "pourquoi": x["pourquoi"]} for x in lignes]

    def _theme(self, con, theme: str, maintenant: dt.datetime, type_: str | None, non_lus: bool, limite: int, debut: int) -> list[dict]:
        opportunites = theme == "opportunites"
        # L'actualité se range par jour puis par intérêt, les opportunités par intérêt. Chaque annonce perd
        # un demi-point par annonce du même type placée avant elle : dix hackathons ne cachent plus un stage.
        # « apparu » et non « moment » : tris a une colonne moment, que SQLite prendrait à la place.
        rang = "ROW_NUMBER() OVER (PARTITION BY t.type ORDER BY t.note DESC, COALESCE(t.date_limite, '9999'), a.groupe DESC)"
        ordre = f"t.note - {rang} * 0.5 DESC, COALESCE(t.date_limite, '9999'), apparu DESC" if opportunites else "DATE(apparu) DESC, t.note DESC, apparu DESC"
        groupes = [x["groupe"] for x in con.execute(
            f"""SELECT a.groupe, MAX({MOMENT}) AS apparu FROM articles a JOIN tris t ON t.groupe = a.groupe
                WHERE a.theme = ? AND a.vu_le >= ? AND t.note >= ? AND t.type <> 'hors_theme'
                  AND (t.date_limite IS NULL OR t.date_limite >= ?) AND (? IS NULL OR t.type = ?)
                  AND NOT (? AND EXISTS (SELECT 1 FROM articles x JOIN etats e ON e.url = x.url
                                         WHERE x.groupe = a.groupe AND e.lu_le IS NOT NULL))
                GROUP BY a.groupe ORDER BY {ordre}, a.groupe DESC LIMIT ? OFFSET ?""",
            (theme, iso(maintenant - dt.timedelta(days=JOURS_LISTE)), NOTE_ACTUALITE if theme == "tendances" else NOTE_LISTE,
             _jour(maintenant), type_, type_, non_lus, limite, debut))]
        return self._fiches(con, groupes)

    def _echeances(self, con, maintenant: dt.datetime) -> list[dict]:
        """Les dates limites à venir : les annonces bien notées, et tous les favoris."""
        return self._fiches(con, [x[0] for x in con.execute(
            """SELECT t.groupe FROM tris t WHERE t.date_limite >= ? AND (t.note >= ? OR EXISTS (
                   SELECT 1 FROM articles a JOIN etats e ON e.url = a.url WHERE a.groupe = t.groupe AND e.favori_le IS NOT NULL))
               ORDER BY t.date_limite, t.note DESC""", (_jour(maintenant), NOTE_ECHEANCE))])

    def _fiches(self, con, groupes: Iterable[int]) -> list[dict]:
        """Un sujet par groupe, dans l'ordre reçu, avec tous les liens qui le racontent."""
        groupes = list(dict.fromkeys(groupes))
        trous = ", ".join("?" * len(groupes))
        articles: dict[int, list[sqlite3.Row]] = {}
        for x in con.execute(
                f"""SELECT a.*, t.titre AS titre_fr, t.note, t.type, t.date_limite, e.lu_le, e.favori_le
                    FROM articles a LEFT JOIN tris t ON t.groupe = a.groupe LEFT JOIN etats e ON e.url = a.url
                    WHERE a.groupe IN ({trous}) ORDER BY a.id""", groupes):
            articles.setdefault(x["groupe"], []).append(x)
        resumes = {x["groupe"]: x for x in con.execute(
            f"""SELECT a.groupe, s.resume, s.pourquoi, MAX(s.jour) FROM selections s JOIN articles a ON a.id = s.article
                WHERE s.rubrique = 'essentiel' AND a.groupe IN ({trous}) GROUP BY a.groupe""", groupes)}
        fiches = []
        for g in groupes:
            tous = sorted(articles.get(g, []), key=preference)
            liens = {x["url"]: x for x in reversed(tous) if x["url"].startswith(("https://", "http://"))}
            if not tous:
                continue
            a, r = tous[0], resumes.get(g)
            fiches.append({
                "id": a["id"], "groupe": g, "theme": a["theme"], "genre": a["genre"],
                "titre": a["titre_fr"] or a["titre"], "titre_original": a["titre"],
                "resume": r["resume"] if r else "", "pourquoi": r["pourquoi"] if r else "", "extrait": a["extrait"][:400],
                "source": a["editeur"] or a["source"], "url": a["url"] if a["url"] in liens else None,
                "autres": [{"source": x["editeur"] or x["source"], "url": u} for u, x in reversed(liens.items()) if u != a["url"]][:5],
                "publie_le": a["publie_le"], "vu_le": a["vu_le"], "note": a["note"], "type": a["type"], "date_limite": a["date_limite"],
                "lu": any(x["lu_le"] for x in tous), "favori": any(x["favori_le"] for x in tous),
            })
        return fiches


def _jour(maintenant: dt.datetime) -> str:
    """La date sur ce PC : une échéance se compte en jours d'ici."""
    return maintenant.astimezone().date().isoformat()
