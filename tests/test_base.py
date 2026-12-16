import datetime as dt

import pytest

from vigia.base import enregistrer, ouvrir
from vigia.collecte import Resultat
from vigia.lecture import UTC, Article
from vigia.sources import Source

JOUR = dt.datetime(2026, 12, 16, 12, tzinfo=UTC)
S = Source("ia", "Blog", "https://a.bj/feed")


@pytest.fixture
def con():
    c = ouvrir(":memory:")
    yield c
    c.close()


def article(cle="1", titre="Gemini Titanium", age=0, **k):
    return Article(titre, f"https://a.bj/{cle}", cle, publie_le=JOUR - dt.timedelta(days=age), **k)


def test_une_seconde_collecte_n_ajoute_rien_mais_note_la_popularite(con):
    assert enregistrer(con, [Resultat(S, [article(mesure=10)])], JOUR) == {"Blog": 1}
    assert enregistrer(con, [Resultat(S, [article(mesure=50)])], JOUR + dt.timedelta(hours=3)) == {"Blog": 0}
    assert [x["valeur"] for x in con.execute("SELECT valeur FROM mesures ORDER BY moment")] == [10, 50]


def test_les_vieux_articles_sont_ignores_sauf_les_annonces(con):
    vieux = [article("1", age=20), article("2", age=20, genre="annonce"), article("3", age=40, genre="annonce")]
    assert enregistrer(con, [Resultat(S, vieux)], JOUR) == {"Blog": 1}


def test_le_groupe_tient_d_une_collecte_a_l_autre(con):
    autre = Source("dev", "Hacker News", "https://h.org")
    enregistrer(con, [Resultat(S, [article("1")])], JOUR)
    enregistrer(con, [Resultat(autre, [article("1", "Autre titre")])], JOUR + dt.timedelta(days=1))
    assert [x["groupe"] for x in con.execute("SELECT groupe FROM articles ORDER BY id")] == [1, 1]


def test_les_tendances_ont_leur_propre_groupe(con):
    enregistrer(con, [Resultat(S, [article("1", genre="tendance"), article("2", genre="tendance")])], JOUR)
    assert [x["groupe"] for x in con.execute("SELECT groupe FROM articles ORDER BY id")] == [1, 2]


def test_les_pannes_sont_comptees_puis_remises_a_zero(con):
    def etat():
        return tuple(con.execute("SELECT echecs, erreur, dernier_succes IS NULL FROM etat_sources").fetchone())

    for _ in range(2):
        enregistrer(con, [Resultat(S, erreur="le site répond 503")], JOUR)
    assert etat() == (2, "le site répond 503", 1)
    enregistrer(con, [Resultat(S)], JOUR)
    assert etat() == (0, "", 0)
