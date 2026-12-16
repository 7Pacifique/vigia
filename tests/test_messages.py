import datetime as dt
import re
from contextlib import closing

import pytest
import requests

from vigia import __main__ as commande
from vigia import telegram as module
from vigia.base import enregistrer, ouvrir
from vigia.collecte import Resultat
from vigia.lecture import UTC, Article
from vigia.messages import PasEncorePret, alerter, chercher_alertes, decouper, digest, ecrire_digest, lire_mots
from vigia.sources import Source
from vigia.telegram import TAILLE_MAX, ErreurTelegram, Telegram

JOUR = dt.datetime(2026, 12, 16, 12, tzinfo=UTC)
CLE = "123:SECRET"


@pytest.fixture
def con():
    with closing(ouvrir(":memory:")) as c:
        yield c


def ajouter(con, titre, *sources, genre="article", note=8, limite=None, quand=JOUR, url="https://a.bj/?a=1&b=2"):
    """Un sujet raconté par plusieurs sources. Renvoie son groupe."""
    cle = titre
    enregistrer(con, [Resultat(Source("ia", s, "https://s"), [Article(titre, url, cle, publie_le=quand, extrait="", genre=genre)]) for s in sources], quand)
    ids = [x[0] for x in con.execute("SELECT id FROM articles WHERE cle = ? ORDER BY id", (cle,))]
    con.execute(f"UPDATE articles SET groupe = ? WHERE id IN ({','.join(map(str, ids))})", (ids[0],))
    con.execute("INSERT OR REPLACE INTO tris VALUES (?, ?, 0, ?, 'annonce', ?, '')", (ids[0], note, titre, limite))
    con.commit()
    return ids[0]


def choisir(con, groupe, titre="Titre", rubrique="essentiel", rang=1):
    con.execute("INSERT INTO selections VALUES ('2026-12-16', ?, ?, ?, ?, 'Résumé', 'Utile')", (rubrique, rang, groupe, titre))
    con.commit()


# --- Digest ---

def test_digest_complet_et_protege(con):
    choisir(con, ajouter(con, "Sujet", "Blog"), "R&D <b>")
    choisir(con, ajouter(con, "Autre", "Presse"), "Match", "tendances")
    ajouter(con, "Bourse Chine", "Offres", genre="annonce", limite="2026-12-19")
    ajouter(con, "Stage lointain", "Emplois", genre="annonce", limite="2027-01-19")
    [texte] = ecrire_digest(con, JOUR)
    assert texte.startswith("<b>Mercredi 16 décembre</b>")
    assert '<a href="https://a.bj/?a=1&amp;b=2">R&amp;D &lt;b&gt;</a>' in texte
    assert "• Dans 3 jours : " in texte and "Stage lointain" not in texte and "Match" in texte


def test_le_digest_ne_part_qu_une_fois(con):
    choisir(con, ajouter(con, "Sujet", "Blog"))
    envoyes = []
    assert digest(con, JOUR, envoyes.append) == 1
    assert digest(con, JOUR, envoyes.append) == 0
    assert len(envoyes) == 1


def test_un_envoi_rate_sera_retente(con):
    choisir(con, ajouter(con, "Sujet", "Blog"))
    def panne(_):
        raise ErreurTelegram("panne")
    with pytest.raises(ErreurTelegram):
        digest(con, JOUR, panne)
    assert digest(con, JOUR, lambda _: None) == 1


def test_sans_essentiel_rien_ne_part(con):
    with pytest.raises(PasEncorePret):
        digest(con, JOUR, lambda _: pytest.fail("rien ne devait partir"))


def test_un_long_digest_est_coupe_entre_deux_sujets():
    blocs = [f"<b>{n}</b>" + "x" * 900 for n in range(10)]
    messages = decouper(blocs)
    assert all(len(m) <= TAILLE_MAX for m in messages)
    assert "\n\n".join(messages) == "\n\n".join(blocs)


# --- Alertes ---

def raisons(con, mots=(), quand=JOUR):
    return [re.search("<b>(.*?)</b>", t)[1] for _, t in chercher_alertes(con, list(mots), quand)]


def test_trois_raisons_d_alerter(con):
    ajouter(con, "Bourse", "Offres", genre="annonce", limite="2026-12-17")
    ajouter(con, "Midjourney V9 arrive", "Blog", note=5)
    ajouter(con, "Claude Titanium", "A", "B", "C", "D")
    assert raisons(con, ["midjourney"]) == ["Date limite demain", "Tu suis « midjourney »", "Repris par 4 sources en 24 heures"]


def test_ce_qui_ne_merite_pas_une_alerte(con):
    ajouter(con, "Bourse moyenne", "O1", genre="annonce", note=7, limite="2026-12-17")
    ajouter(con, "Bourse lointaine", "O2", genre="annonce", limite="2026-12-25")
    ajouter(con, "Bourse expirée", "O3", genre="annonce", limite="2026-12-15")
    ajouter(con, "Trois médias", "A", "B", "C")
    ajouter(con, "Fait divers repris partout", "E", "F", "G", "H", note=2)
    ajouter(con, "Vieux Midjourney", "Archives", quand=JOUR - dt.timedelta(days=3))
    choisir(con, ajouter(con, "Midjourney dans le digest", "Blog", "B2", "B3", "B4"))
    assert raisons(con, ["Midjourney"]) == []


@pytest.mark.parametrize("mot, titre, trouve", [
    ("bénin", "Le Benin numérise", True), ("agent", "Des agents IA", True), ("IA", "Les médias", False), ("C++", "Écrire en C++ vite", True), ("mobile money", "Mobile Money au Bénin", True)])
def test_mots_suivis(con, mot, titre, trouve):
    ajouter(con, titre, "Blog")
    assert bool(raisons(con, [mot])) is trouve


def test_une_alerte_ne_revient_pas_et_leur_nombre_est_limite(con):
    for n, nom in enumerate(["Alpha", "Cosmos", "Delta", "Galaxie", "Saturne"]):
        ajouter(con, f"Bourse {nom}", f"O{n}", genre="annonce", limite="2026-12-18")
    envoyes = []
    assert alerter(con, [], JOUR, envoyes.append) == 3
    assert alerter(con, [], JOUR + dt.timedelta(hours=3), envoyes.append) == 0  # plafond du jour
    assert alerter(con, [], JOUR + dt.timedelta(hours=25), envoyes.append) == 2  # les deux autres, pas les mêmes
    assert len(envoyes) == 2


def test_lire_mots(tmp_path):
    (tmp_path / "m.txt").write_text("\ufeff# commentaire\nMidjourney  # outil\n\nMobile Money\n", encoding="utf-8")
    assert lire_mots(tmp_path / "m.txt") == ["Midjourney", "Mobile Money"]
    assert lire_mots(tmp_path / "rien.txt") == []


# --- Telegram ---

def brancher(monkeypatch, *reponses):
    envois = []
    def post(url, json, timeout):
        envois.append((url, json))
        code, corps = reponses[len(envois) - 1]
        if isinstance(corps, Exception):
            raise corps
        return type("R", (), {"status_code": code, "json": lambda self: corps})()
    monkeypatch.setattr(module.requests, "post", post)
    monkeypatch.setattr(module.time, "sleep", lambda _: None)
    return envois


def test_envoi_et_attente_demandee(monkeypatch):
    envois = brancher(monkeypatch, (429, {"ok": False, "parameters": {"retry_after": 2}}), (200, {"ok": True, "result": {}}))
    Telegram(CLE, "42").envoyer("bonjour")
    assert len(envois) == 2 and envois[1][1]["chat_id"] == "42"


@pytest.mark.parametrize("reponse", [
    (0, requests.ConnectionError(f"https://api.telegram.org/bot{CLE}/sendMessage")), (401, {"ok": False, "description": f"bad {CLE}"}), (400, {"ok": False, "description": f"bad {CLE}"})])
def test_la_cle_n_apparait_jamais_dans_une_erreur(monkeypatch, reponse):
    brancher(monkeypatch, reponse)
    with pytest.raises(ErreurTelegram) as e:
        Telegram(CLE, "42").envoyer("x")
    assert "SECRET" not in str(e.value) and e.value.__cause__ is None


def test_trouver_le_numero_de_conversation(monkeypatch, capsys):
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    message = {"message": {"chat": {"id": 42, "type": "private", "first_name": "Awa"}}}
    brancher(monkeypatch, (200, {"ok": True, "result": {"username": "vigia_bot"}}), (200, {"ok": True, "result": [message]}))
    assert commande.regler_telegram(Telegram(CLE)) == 0
    sortie = capsys.readouterr().out
    assert "@vigia_bot" in sortie and "TELEGRAM_CHAT_ID=42" in sortie and "Awa" in sortie
