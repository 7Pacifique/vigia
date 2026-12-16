import datetime as dt
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from vigia import api
from vigia.base import enregistrer, iso, ouvrir
from vigia.collecte import Resultat
from vigia.lecture import UTC, Article
from vigia.sources import Source

JOUR = dt.datetime(2026, 12, 16, 12, tzinfo=UTC)


@pytest.fixture
def veille(tmp_path):
    """Cinq sujets : un raconté deux fois, une annonce à venir, une expirée, un hors thème, un d'hier."""
    chemin = tmp_path / "vigia.db"
    def a(cle, titre, genre="article", jours=0, url=None, extrait="Texte"):
        return Article(titre, url or f"https://x.bj/{cle}", cle, publie_le=JOUR - dt.timedelta(days=jours), extrait=extrait, genre=genre)
    with closing(ouvrir(chemin)) as con:
        enregistrer(con, [
            Resultat(Source("ia", "Hacker News", "https://h"), [a("1", "Gemini Titanium released today", url="https://hn.com/1")]),
            Resultat(Source("ia", "Blog", "https://b"), [a("2", "Élections au pôle Nord"), a("3", "Claude Widgets", jours=1), a("6", "Piège", url="javascript:alert(1)")]),
            Resultat(Source("opportunites", "Offres", "https://o"), [a("4", "Stage web à Cotonou", "annonce"), a("5", "Bourse Chine", "annonce")]),
        ], JOUR)
        # Le second article raconte le même sujet que le premier.
        enregistrer(con, [Resultat(Source("ia", "Numerama", "https://n"), [a("7", "Gemini Titanium released today")])], JOUR)
        con.execute("UPDATE articles SET groupe = 1 WHERE cle = '7'")
        for cle, note, type_, limite in (("1", 9, "annonce", None), ("2", 1, "hors_theme", None), ("3", 8, "annonce", None),
                                         ("4", 8, "stage", "2026-12-18"), ("5", 8, "bourse", "2026-12-10"), ("6", 5, "analyse", None)):
            con.execute("INSERT INTO tris SELECT id, ?, 0, titre, ?, ?, ? FROM articles WHERE cle = ?", (note, type_, limite, iso(JOUR), cle))
        con.execute("INSERT INTO selections VALUES ('2026-12-16', 'essentiel', 1, 1, 'Titre du jour', 'Résumé', 'Pour toi')")
        con.execute("INSERT INTO selections SELECT '2026-12-15', 'essentiel', 1, id, 'Hier', 'R', 'P' FROM articles WHERE cle = '3'")
        con.commit()
    return chemin


@pytest.fixture
def client(veille, monkeypatch):
    monkeypatch.setattr(api, "maintenant", lambda: JOUR)
    with TestClient(api.creer_app(veille, veille.with_name("perso.db")), base_url="http://127.0.0.1") as c:
        yield c


def titres(r):
    assert r.status_code == 200, r.text
    return [x["titre"] for x in r.json()["sujets"]]


def test_accueil(client):
    r = client.get("/api/accueil").json()
    assert (r["jour"], r["jours"]) == ("2026-12-16", ["2026-12-16", "2026-12-15"])
    sujet = r["essentiel"][0]
    assert (sujet["titre"], sujet["resume"], sujet["pourquoi"]) == ("Titre du jour", "Résumé", "Pour toi")
    # Le média passe avant l'agrégateur, qui reste accessible.
    assert sujet["source"] == "Numerama" and sujet["autres"] == [{"source": "Hacker News", "url": "https://hn.com/1"}]
    assert [x["titre"] for x in r["echeances"]] == ["Stage web à Cotonou"]
    assert "Gemini Titanium released today" not in [x["titre"] for x in r["themes"]["ia"]]


def test_un_jour_passe_ou_inconnu(client):
    assert client.get("/api/accueil?jour=2026-12-15").json()["essentiel"][0]["titre"] == "Hier"
    assert client.get("/api/accueil?jour=2020-01-01").json()["jour"] == "2026-12-16"


def test_theme_par_jour_puis_par_note_sans_le_hors_theme(client):
    assert titres(client.get("/api/themes/ia")) == ["Gemini Titanium released today", "Piège", "Claude Widgets"]
    assert client.get("/api/themes/inconnu").status_code == 422


def test_opportunites_sans_les_expirees_et_par_type(client):
    assert titres(client.get("/api/themes/opportunites")) == ["Stage web à Cotonou"]
    assert titres(client.get("/api/themes/opportunites?type=bourse")) == []


def test_un_type_abondant_ne_cache_pas_les_autres(client, veille):
    with closing(ouvrir(veille)) as con:
        hackathons = [Article(f"Hackathon {m}", f"https://h.bj/{m}", m, genre="annonce") for m in ("Alpha", "Cosmos", "Delta", "Galaxie")]
        enregistrer(con, [Resultat(Source("opportunites", "Devpost", "https://d"), hackathons)], JOUR)
        con.execute("INSERT INTO tris SELECT id, 9, 0, titre, 'concours', NULL, '' FROM articles WHERE source = 'Devpost'")
        con.commit()
    assert titres(client.get("/api/themes/opportunites")).index("Stage web à Cotonou") == 2  # noté 8, après deux hackathons notés 9


@pytest.mark.parametrize("q, attendu", [("elections POLE", 1), ("numerama titanium", 1), ("%", 0), ("_", 0), ("  ", 0), ("bourse", 1)])
def test_recherche_sans_accents_dans_toutes_les_archives(client, q, attendu):
    assert len(titres(client.get("/api/recherche", params={"q": q}))) == attendu


def test_lu_et_favori_valent_pour_tout_le_sujet_et_survivent_a_une_base_refaite(client, veille):
    r = client.put("/api/sujets/1", json={"favori": True, "lu": True}).json()
    assert r["favori"] and r["lu"]
    assert titres(client.get("/api/favoris")) == ["Gemini Titanium released today"]
    assert "Gemini Titanium released today" not in titres(client.get("/api/themes/ia?non_lus=true"))
    with closing(ouvrir(veille)) as con, con:  # les numéros changent, pas les adresses
        con.execute("PRAGMA foreign_keys = OFF")
        con.execute("DELETE FROM selections")
        con.execute("UPDATE articles SET id = id + 100, groupe = groupe + 100")
        con.execute("UPDATE tris SET groupe = groupe + 100")
    assert titres(client.get("/api/favoris")) == ["Gemini Titanium released today"]
    assert not client.put("/api/sujets/101", json={"favori": False}).json()["favori"]
    assert titres(client.get("/api/favoris")) == []
    assert client.put("/api/sujets/9999", json={"lu": True}).status_code == 404


def test_un_favori_garde_sa_date_limite_meme_mal_note(client, veille):
    with closing(ouvrir(veille)) as con, con:
        con.execute("UPDATE tris SET note = 2 WHERE type = 'stage'")
        numero = con.execute("SELECT id FROM articles WHERE cle = '4'").fetchone()[0]
    assert titres(client.get("/api/echeances")) == []
    client.put(f"/api/sujets/{numero}", json={"favori": True})
    assert titres(client.get("/api/echeances")) == ["Stage web à Cotonou"]


def test_un_lien_dangereux_n_est_pas_transmis(client):
    sujet = next(x for x in client.get("/api/themes/ia").json()["sujets"] if x["titre"] == "Piège")
    assert sujet["url"] is None and sujet["autres"] == []


def test_ferme_aux_autres_sites_et_en_lecture_seule(client, veille):
    assert client.put("/api/sujets/1", json={"lu": True}, headers={"Origin": "https://pirate.com"}).status_code == 403
    assert client.get("/api/accueil", headers={"Host": "pirate.com"}).status_code == 400
    with api.Consultation(veille, veille.with_name("perso.db"))._base() as con, pytest.raises(Exception, match="readonly"):
        con.execute("DELETE FROM articles")


def test_sans_collecte_un_message_clair(tmp_path):
    with TestClient(api.creer_app(tmp_path / "rien.db", tmp_path / "p.db"), base_url="http://127.0.0.1") as c:
        r = c.get("/api/accueil")
    assert r.status_code == 503 and "collecter" in r.json()["detail"]
    assert not (tmp_path / "rien.db").exists()
