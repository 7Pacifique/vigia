import datetime as dt
import re
from contextlib import closing

import pytest

from vigia.base import enregistrer, ouvrir
from vigia.collecte import Resultat
from vigia.lecture import UTC, Article, lire_page
from vigia.selection import candidats, essentiel, signaux, tendances
from vigia.sources import Source
from vigia.tri import trier

JOUR = dt.datetime(2026, 12, 16, 12, tzinfo=UTC)


class FausseIA:
    """Répond avec la fonction donnée, et garde les questions reçues."""

    def __init__(self, repondre):
        self.repondre, self.questions = repondre, []

    def demander(self, consigne, donnees, schema):
        self.questions.append(donnees)
        return {"sujets": self.repondre(donnees)}


@pytest.fixture
def con():
    with closing(ouvrir(":memory:")) as c:
        yield c


def ajouter(con, *articles, source="Blog", theme="ia"):
    enregistrer(con, [Resultat(Source(theme, source, "https://a.bj"), list(articles))], JOUR)


def article(n, titre, **k):
    return Article(titre, f"https://a.bj/{n}", str(n), **{"publie_le": JOUR, "extrait": f"Texte {n}", **k})


def note(numero, note=8, **k):
    return {"numero": numero, "note": note, "promo": False, "titre": f"T{numero}", "categorie": "annonce", **k}


def noter(con, *notes):
    trier(con, FausseIA(lambda _: list(notes)), "profil", JOUR)


def test_le_code_applique_le_plafond_de_la_categorie(con):
    ajouter(con, article(1, "Use Redis With Python"), article(2, "Nouveau modèle Titanium"))
    noter(con, note(1, 9, categorie="tutoriel"), note(2, 9))
    assert [x["note"] for x in con.execute("SELECT note FROM tris ORDER BY groupe")] == [5, 9]


def test_un_sujet_oublie_est_redemande(con):
    ajouter(con, article(1, "Alpha Titanium"), article(2, "Beta Carbone"))
    ia = FausseIA(lambda _: [note(1)])  # ne note jamais que le premier
    assert trier(con, ia, "profil", JOUR) == 2
    assert len(ia.questions) == 2


def annonce(numero, accessible=True, date=""):
    return note(numero, accessible=accessible, type="stage", date_limite=date)


def test_annonce_inaccessible_et_date_inventee(con):
    ajouter(con, article(1, "Stage Master", genre="annonce"), article(2, "Stage web", genre="annonce", extrait="Avant le 20 décembre 2026"),
            article(3, "Stage mobile", genre="annonce", extrait="Sans échéance"), theme="opportunites")
    noter(con, annonce(1, accessible=False), annonce(2, date="2026-12-20"), annonce(3, date="2026-12-25"))
    assert [tuple(x) for x in con.execute("SELECT note, date_limite FROM tris ORDER BY groupe")] == [(1, None), (8, "2026-12-20"), (8, None)]


def test_une_annonce_expiree_n_est_pas_candidate(con):
    ajouter(con, article(1, "Stage web", genre="annonce", extrait="Avant le 10 décembre 2026"), theme="opportunites")
    noter(con, annonce(1, date="2026-12-10"))
    assert candidats(con, JOUR) == []


def test_chaque_theme_a_sa_place_et_une_annonce_par_type(con):
    for i in range(5):
        ajouter(con, article(i, f"Modèle{i} Titanium{i}"), source=f"IA{i}")
    ajouter(con, article(10, "Agence Pandora"), source="Pub", theme="creation")
    for i, nom in ((20, "Hackathon Cosmos"), (21, "Marathon Galaxie"), (22, "Bannières boutique")):
        ajouter(con, article(i, nom, genre="annonce"), source=f"O{i}", theme="opportunites")
    types = {"Hackathon Cosmos": ("hackathon", 9), "Marathon Galaxie": ("hackathon", 9), "Bannières boutique": ("mission", 8)}

    def repondre(donnees):
        sujets = []
        for x in con.execute("SELECT titre FROM articles"):
            if (m := re.search(rf"(?m)^(?:numero : )?(\d+)\b(?:(?!\n\n)[\s\S])*?{re.escape(x['titre'])}", donnees)):
                t, n = types.get(x["titre"], ("", 6 if "Pandora" in x["titre"] else 9))
                sujets.append(note(int(m[1]), n, accessible=True, type=t, date_limite=""))
        return sujets

    trier(con, FausseIA(repondre), "profil", JOUR)
    choix = candidats(con, JOUR)
    assert "creation" in [x["theme"] for x in choix[:4]]
    assert sorted(x["type"] for x in choix if x["genre"] == "annonce") == ["hackathon", "mission"]
    assert "mission" in [x["type"] for x in choix[:4]]  # malgré cinq sujets mieux notés


def texte(numero, **k):
    return {"numero": numero, "doublon_de": 0, "ecarter": False, "titre": f"T{numero}", "resume": "R", "pourquoi": "P", **k}


def sans_page(url, **_):
    raise OSError("page illisible")


def lignes(con, rubrique):
    return [x["titre"] for x in con.execute("SELECT titre FROM selections WHERE rubrique = ? ORDER BY rang", (rubrique,))]


def test_essentiel_ecarte_fusionne_et_ignore_les_numeros_inventes(con):
    for i, titre in enumerate(["Gemini Titanium sort", "Le modèle de Google arrive", "Guerre lointaine"], 1):
        ajouter(con, article(i, titre), source=f"S{i}")
    noter(con, *(note(i) for i in (1, 2, 3)))
    ia = FausseIA(lambda _: [texte(1), texte(2, doublon_de=1), texte(3, ecarter=True), texte(99)])
    assert essentiel(con, ia, "profil", JOUR, sans_page) == 1
    assert lignes(con, "essentiel") == ["T1"]
    assert con.execute("SELECT COUNT(DISTINCT groupe) FROM articles").fetchone()[0] == 2


def test_un_sujet_deja_montre_hier_ne_revient_pas(con):
    ajouter(con, article(1, "Gemini Titanium sort"))
    noter(con, note(1))
    essentiel(con, FausseIA(lambda _: [texte(1)]), "profil", JOUR, sans_page)
    assert len(candidats(con, JOUR)) == 1  # relancer le même jour reste possible
    assert candidats(con, JOUR + dt.timedelta(hours=20)) == []


def test_l_essentiel_lit_la_page_de_l_article(con):
    ajouter(con, article(1, "Gemini Titanium sort"))
    noter(con, note(1))
    ia = FausseIA(lambda _: [texte(1)])
    page = "<nav><p>" + "menu " * 30 + "</p></nav><article><p>" + "Un détail important de la page. " * 5 + "</p></article>"
    essentiel(con, ia, "profil", JOUR, lambda url, **_: page.encode())
    assert "détail important" in ia.questions[0] and "menu" not in ia.questions[0]


def test_tendances_limitent_le_sport_et_classent_par_nombre_de_sites(con):
    for i, nom in enumerate(["Google Trends Bénin", "Wikipédia FR"], 1):
        ajouter(con, *(article(f"{nom}{t}", t, genre="tendance", mesure=100) for t in ("psg", "barça", "bolloré")), source=nom, theme="tendances")
    choix = signaux(con, JOUR)
    n = {(famille, titre): i for i, (_, famille, titre, _) in enumerate(choix, 1)}
    def sujet(titre, sport, *cles):
        return {"titre": titre, "resume": "R", "sport": sport, "numeros": [n[c] for c in cles]}
    ia = FausseIA(lambda _: [
        sujet("PSG", True, ("Google Trends Bénin", "psg")), sujet("Barça", True, ("Google Trends Bénin", "barça")),
        sujet("Bolloré", False, ("Google Trends Bénin", "bolloré"), ("Wikipédia", "bolloré"))])
    tendances(con, ia, JOUR, sport_max=1)
    assert lignes(con, "tendances") == ["Bolloré", "PSG"]


def test_une_video_explose_par_rapport_a_sa_chaine(con):
    vieux = JOUR - dt.timedelta(days=3)
    videos = [article(i, f"Sujet{i} ordinaire", genre="video", mesure=3000, publie_le=vieux) for i in range(6)]
    videos += [article(10, "Le scandale", genre="video", mesure=90000), article(11, "Journal du 16 décembre 2026", genre="video", mesure=90000)]
    ajouter(con, *videos, source="Chaîne")
    assert [(f, t) for _, f, t, _ in signaux(con, JOUR)] == [("YouTube", "Le scandale")]


def test_lire_page_sans_menu():
    assert lire_page(b"<main><p>Court</p><p>" + b"a " * 40 + b"</p></main>") == ("a " * 40).strip()
