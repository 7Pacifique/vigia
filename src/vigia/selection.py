"""Choisir et résumer : l'essentiel du jour, et ce qui explose partout.

Le code choisit les candidats et applique les règles ; l'IA rédige, repère
les sujets racontés deux fois, et ne peut citer que les numéros reçus.
"""

from __future__ import annotations

import datetime as dt
import re
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import median

from .base import iso
from .collecte import telecharger
from .dates import passage
from .doublons import DATE, mots
from .ia import ENTIER, IA, OUI_NON, TEXTE, liste, objet
from .lecture import lire_page, sans_accents
from .tri import PRUDENCE

ESSENTIEL_MAX = 8
CANDIDATS = 12  # au-delà, la question dépasse la limite par minute de Groq
TEXTE_MAX = 900
NOTE_MIN = 6
PAR_THEME = 4
PAR_SOURCE = 2
ANNONCES_MAX = 3
HEURES = 30  # un peu plus d'un jour, pour ne rien perdre entre deux matins

TENDANCES_MAX = 8
SIGNAUX_PAR_FAMILLE = 7

REDACTION = """resume : deux phrases en français simple, sur les faits écrits dans le texte fourni.
  N'ajoute aucun fait, chiffre ou nom absent du texte. Si le texte est trop court, une seule phrase suffit."""

CONSIGNE_ESSENTIEL = """Tu écris « l'essentiel du jour » d'une veille personnelle. Voici le profil du lecteur :
{profil}

Pour chaque sujet reçu, donne :
- numero.
- doublon_de : le numéro d'un autre sujet reçu qui raconte la même nouvelle, même dans une autre langue. Sinon 0.
- ecarter : vrai si le texte ne dit pas concrètement ce qui est nouveau, si le sujet est hors du profil (politique,
  guerre, sport), ou si c'est une annonce à laquelle le lecteur ne peut pas postuler. Compare bien le niveau d'études
  demandé au sien : un stage pour étudiants en Master 2 est à écarter pour un étudiant en licence.
- titre : en français, 90 caractères au plus, clair et fidèle. Jamais le nom du média.
- {redaction}
- pourquoi : une phrase qui tutoie le lecteur et dit ce que cette nouvelle change concrètement pour lui
  (ce qu'il peut essayer, apprendre, proposer ou éviter). Elle doit découler du texte. Pas de formule vague comme
  « te permet de rester informé », pas de promesse. Ne lui prête aucun projet, client ou application que le profil
  ne mentionne pas.
""" + PRUDENCE

CONSIGNE_TENDANCES = """Voici des signaux relevés aujourd'hui sur plusieurs sites : recherches, pages lues, vidéos,
discussions, projets. Tu en tires la liste de ce qui fait le plus parler, tous domaines confondus.

Regroupe les signaux qui parlent du même événement, puis donne pour chaque sujet, du plus fort au plus faible :
- numeros : les numéros des signaux regroupés.
- titre : en français, 90 caractères au plus, compréhensible sans contexte : qui, quoi.
- {redaction}
- sport : vrai s'il s'agit de sport (match, joueur, club, transfert, compétition).
Écarte ce qui n'est pas un événement : météo, horoscope, émission régulière, page Wikipédia sans actualité connue.
Un sujet présent sur plusieurs sites passe avant un sujet présent sur un seul. Varie les domaines. 12 sujets au plus.
""" + PRUDENCE

SCHEMA_ESSENTIEL = objet(sujets=liste(objet(numero=ENTIER, doublon_de=ENTIER, ecarter=OUI_NON, titre=TEXTE, resume=TEXTE, pourquoi=TEXTE)))
SCHEMA_TENDANCES = objet(sujets=liste(objet(numeros=liste(ENTIER), titre=TEXTE, resume=TEXTE, sport=OUI_NON)))


def candidats(con: sqlite3.Connection, maintenant: dt.datetime) -> list[sqlite3.Row]:
    """Les sujets les mieux notés : d'abord les annonces et le meilleur de chaque thème, puis les suivants.

    Une seule annonce par type (hackathon, mission, bourse…) : sinon un seul type prend toutes les places.
    """
    lignes = con.execute(
        """SELECT t.groupe, t.note, t.type, t.date_limite, a.id, a.theme, a.source, a.genre, a.titre, a.url,
                  MAX(LENGTH(a.extrait) - 10000 * (a.genre = 'video') - 20000 * (a.source = 'Hacker News')) AS longueur, a.extrait, COUNT(DISTINCT a.source) AS sources
           FROM tris t JOIN articles a ON a.groupe = t.groupe
           WHERE t.note >= ? AND NOT t.promo
             AND (t.date_limite IS NULL OR t.date_limite >= ?)
             AND t.groupe NOT IN (SELECT x.groupe FROM selections s JOIN articles x ON x.id = s.article
                                  WHERE s.rubrique = 'essentiel' AND s.jour < ?)
           GROUP BY t.groupe
           HAVING MAX(CASE a.genre WHEN 'annonce' THEN a.vu_le ELSE COALESCE(a.publie_le, a.vu_le) END) >= ?
           ORDER BY t.note + MIN(COUNT(DISTINCT a.source) - 1, 2) DESC, MAX(COALESCE(a.publie_le, a.vu_le)) DESC""",
        (NOTE_MIN, maintenant.date().isoformat(), maintenant.date().isoformat(), iso(maintenant - dt.timedelta(hours=HEURES))),
    ).fetchall()
    themes, sources, types, choisis = Counter(), Counter(), set(), []
    for par_theme in (1, PAR_THEME):
        for x in lignes:
            annonce = x["genre"] == "annonce"
            if (x in choisis or themes[x["theme"]] >= (ANNONCES_MAX if annonce else par_theme)
                    or sources[x["source"]] >= PAR_SOURCE or (annonce and x["type"] in types)):
                continue
            themes[x["theme"]] += 1
            sources[x["source"]] += 1
            if annonce:
                types.add(x["type"])
            choisis.append(x)
    return choisis[:CANDIDATS]


def texte_complet(x: sqlite3.Row, telecharger=telecharger) -> str:
    """Le texte à résumer : la page de l'article si elle est lisible, sinon l'extrait du flux."""
    extrait = re.sub(r"https?://\S+", "", x["extrait"])
    if x["source"] == "Hacker News":
        extrait = ""  # seulement un nombre de commentaires
    # Vidéos : pas de texte à lire. Google News : son lien ne mène pas directement à l'article.
    if x["genre"] != "video" and "news.google.com" not in x["url"] and len(extrait) < 2 * TEXTE_MAX:
        try:
            page = lire_page(telecharger(x["url"], attente=2))
        except Exception:  # page protégée ou lente : on garde l'extrait
            page = ""
        if len(page) > len(extrait):
            extrait = f"{extrait[:200]} {page}"
    return passage(extrait, TEXTE_MAX - 300) if x["genre"] == "annonce" else extrait[:TEXTE_MAX]


def essentiel(con: sqlite3.Connection, ia: IA, profil: str, maintenant: dt.datetime, telecharger=telecharger) -> int:
    """Écrit l'essentiel du jour. Le relancer remplace la version du jour."""
    choix = candidats(con, maintenant)
    if not choix:
        return 0
    with ThreadPoolExecutor(6) as pool:
        pages = list(pool.map(lambda x: texte_complet(x, telecharger), choix))
    donnees = "\n\n".join(
        f"numero : {n}\nmedia : {x['source']}\ntitre : {x['titre']}\n"
        f"texte : {pages[n - 1] or '(aucun)'}"
        + (f"\ndate limite : {x['date_limite']}" if x["date_limite"] else "")
        for n, x in enumerate(choix, 1))
    reponse = ia.demander(CONSIGNE_ESSENTIEL.format(profil=profil, redaction=REDACTION), donnees, SCHEMA_ESSENTIEL)
    textes = {s["numero"]: s for s in reponse["sujets"] if s["resume"].strip()}
    retenus = []
    with con:
        for n, x in enumerate(choix, 1):
            s = textes.get(n)
            if not s or s["ecarter"]:
                continue
            original = s["doublon_de"]
            # On garde le premier des deux ; l'autre rejoint son groupe.
            if 0 < original < n and original in textes and choix[original - 1]["genre"] == x["genre"]:
                con.execute("UPDATE articles SET groupe = ? WHERE groupe = ?", (choix[original - 1]["groupe"], x["groupe"]))
                con.execute("DELETE FROM tris WHERE groupe = ?", (x["groupe"],))
                continue
            retenus.append((x["id"], s["titre"], s["resume"], s["pourquoi"]))
        return _enregistrer(con, maintenant, "essentiel", retenus[:ESSENTIEL_MAX])


def signaux(con: sqlite3.Connection, maintenant: dt.datetime) -> list[tuple[int, str, str, str]]:
    """Ce qui monte sur chaque famille de sites : (article, famille, titre, détail)."""
    frais = iso(maintenant - dt.timedelta(hours=HEURES))
    titres = [(x["titre"], set(mots(x["titre"]))) for x in con.execute(
        "SELECT titre FROM articles WHERE genre IN ('article', 'video') AND COALESCE(publie_le, vu_le) >= ?"
        " ORDER BY publie_le DESC", (frais,))]

    def presse_sur(nom: str) -> str:
        """Titres récents qui citent ce nom : une recherche seule ne dit pas ce qui se passe."""
        cherches = set(mots(nom))
        if not cherches or (len(cherches) == 1 and len(min(cherches)) < 6):
            return ""
        trouves = [t for t, sac in titres if cherches <= sac][:2]
        return " Dans la presse : " + " / ".join(trouves) if trouves else ""

    derniere = """SELECT a.id, a.source, a.genre, a.titre, a.extrait, a.publie_le, a.vu_le, m.valeur
                  FROM articles a JOIN mesures m ON m.article = a.id
                  WHERE m.moment = (SELECT MAX(moment) FROM mesures WHERE article = a.id)"""
    lignes = con.execute(derniere + " ORDER BY m.valeur DESC").fetchall()
    trouves = []

    def ajouter(famille: str, choisis, detail) -> None:
        vus = set()
        for x in choisis:
            if x["titre"].lower() not in vus and len(vus) < SIGNAUX_PAR_FAMILLE:
                vus.add(x["titre"].lower())
                trouves.append((x["id"], famille, x["titre"], detail(x)))

    recents = [x for x in lignes if x["vu_le"] >= frais or (x["publie_le"] or "") >= frais]
    for pays in sorted({x["source"] for x in recents if x["source"].startswith("Google Trends")}):
        ajouter(pays, [x for x in recents if x["source"] == pays], 
                lambda x: f"{x['valeur']}+ recherches. {x['extrait'][:150]}{presse_sur(x['titre'])}")
    ajouter("Wikipédia", [x for x in recents if x["genre"] == "tendance" and not x["source"].startswith("Google Trends")],
            lambda x: f"{x['valeur']} lectures en un jour.{presse_sur(x['titre'])}")
    ajouter("Hacker News", [x for x in recents if x["source"] == "Hacker News"], lambda x: f"{x['valeur']} points")
    ajouter("GitHub", [x for x in recents if x["genre"] == "depot"], lambda x: f"{x['valeur']} étoiles en moins de 7 jours. {x['extrait'][:150]}")

    # Une vidéo explose si elle dépasse nettement ce que sa chaîne fait d'habitude. Les vidéos du jour
    # n'ont pas encore fait leurs vues : elles ne servent de repère que s'il n'y en a pas assez d'autres.
    hier = iso(maintenant - dt.timedelta(hours=24))
    toutes: dict[str, list[int]] = {}
    anciennes: dict[str, list[int]] = {}
    for x in lignes:
        if x["genre"] == "video":
            toutes.setdefault(x["source"], []).append(x["valeur"])
            if (x["publie_le"] or x["vu_le"]) < hier:
                anciennes.setdefault(x["source"], []).append(x["valeur"])
    par_chaine = {s: anciennes[s] if len(anciennes.get(s, [])) >= 5 else v for s, v in toutes.items()}
    videos = [(x["valeur"] / max(median(par_chaine[x["source"]]), 1), x) for x in recents
              # Un titre daté est une émission régulière, pas un événement.
              if x["genre"] == "video" and not DATE.search(sans_accents(x["titre"])) and len(par_chaine[x["source"]]) >= 5 and x["valeur"] >= 2000]
    videos = sorted((v for v in videos if v[0] >= 2), key=lambda v: -v[0])
    rapports = {x["id"]: r for r, x in videos}
    ajouter("YouTube", [x for _, x in videos],
            lambda x: f"{x['source']} : {x['valeur']} vues, {rapports[x['id']]:.0f} fois plus que d'habitude. {x['extrait'][:150]}")

    presse = con.execute(
        """SELECT id, source, titre, extrait, MAX(LENGTH(extrait) - 10000 * (source = 'Hacker News')) AS longueur, COUNT(DISTINCT source) AS n FROM articles
           WHERE genre IN ('article', 'video') AND COALESCE(publie_le, vu_le) >= ?
           GROUP BY groupe HAVING n >= 2 OR source LIKE 'À la une%' ORDER BY n DESC, publie_le DESC""", (frais,)).fetchall()
    ajouter("Presse", presse, lambda x: f"repris par {x['n']} sources. {x['extrait'][:150]}" if x["n"] > 1 else "à la une de Google News")
    return trouves


def tendances(con: sqlite3.Connection, ia: IA, maintenant: dt.datetime, sport_max: int = 1) -> int:
    choix = signaux(con, maintenant)
    if not choix:
        return 0
    donnees = "\n".join(f"{n}. [{famille}] {titre} — {detail}" for n, (_, famille, titre, detail) in enumerate(choix, 1))
    reponse = ia.demander(CONSIGNE_TENDANCES.format(redaction=REDACTION), donnees, SCHEMA_TENDANCES)
    retenus, sport, pris = [], 0, set()
    for s in reponse["sujets"]:
        numeros = [n for n in s["numeros"] if 1 <= n <= len(choix) and n not in pris]
        if not numeros or (s["sport"] and sport >= sport_max):
            continue
        sport += s["sport"]
        pris.update(numeros)
        ou = list(dict.fromkeys(choix[n - 1][1] for n in numeros))
        retenus.append((-len(ou), s["sport"], choix[numeros[0] - 1][0], s["titre"], s["resume"], "Vu sur : " + ", ".join(ou)))
    # Le plus repris d'abord, le sport après les autres ; sinon, l'ordre de l'IA.
    retenus = [r[2:] for r in sorted(retenus, key=lambda r: r[:2])]
    with con:
        return _enregistrer(con, maintenant, "tendances", retenus[:TENDANCES_MAX])


def _enregistrer(con: sqlite3.Connection, maintenant: dt.datetime, rubrique: str, retenus: list[tuple]) -> int:
    jour = maintenant.date().isoformat()
    con.execute("DELETE FROM selections WHERE jour = ? AND rubrique = ?", (jour, rubrique))
    con.executemany(
        "INSERT INTO selections (jour, rubrique, rang, article, titre, resume, pourquoi) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(jour, rubrique, rang, article, t.strip(), r.strip(), p.strip()) for rang, (article, t, r, p) in enumerate(retenus, 1)])
    return len(retenus)
