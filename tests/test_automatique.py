"""La tournée, l'allègement de la base, la synchronisation et la fenêtre."""

import datetime as dt
import subprocess
import threading
import time
import urllib.request
from contextlib import closing

import pytest

from vigia import bureau, synchro
from vigia import tournee as module
from vigia.api import Presence
from vigia.base import enregistrer, iso, ouvrir, purger
from vigia.collecte import Resultat
from vigia.ia import IAIndisponible
from vigia.lecture import UTC, Article
from vigia.sources import Source

JOUR = dt.datetime(2026, 12, 16, 7, 40).astimezone().astimezone(UTC)  # 7 h 40, heure locale
SOURCE = Source("ia", "Blog", "https://b.bj")


@pytest.fixture
def con():
    with closing(ouvrir(":memory:")) as c:
        yield c


# --- Tournée ---

class FausseIA:
    def __init__(self, marche=True):
        self.marche = marche

    def demander(self, consigne, donnees, schema):
        if not self.marche:
            raise IAIndisponible("quota atteint")
        if "tu tries" in consigne.lower():
            return {"sujets": [{"numero": 1, "note": 9, "promo": False, "titre": "T", "categorie": "annonce"}]}
        if "doublon_de" in consigne:
            return {"sujets": [{"numero": 1, "doublon_de": 0, "ecarter": False, "titre": "T", "resume": "R", "pourquoi": "P"}]}
        return {"sujets": []}


class FauxTelegram:
    def __init__(self):
        self.envoyes = []

    def envoyer(self, texte):
        self.envoyes.append(texte)


@pytest.fixture
def lancer(con, monkeypatch):
    monkeypatch.setattr(module, "collecter", lambda sources, quand: [Resultat(SOURCE, [Article("Gemini Titanium", "https://b.bj/1", "1", publie_le=JOUR, extrait="x" * 2000)])])
    monkeypatch.setattr(module, "attendre", lambda *_: None)
    telegram = FauxTelegram()
    def faire(ia, quand=JOUR):
        return module.tournee(con, [SOURCE], {}, "profil", [], dt.time(8), ia, telegram, lambda: quand, lambda _: None)
    faire.telegram = telegram
    return faire


def test_le_digest_part_une_seule_fois_par_jour(lancer):
    assert lancer(FausseIA()) and lancer(FausseIA(), JOUR + dt.timedelta(hours=6))
    assert len(lancer.telegram.envoyes) == 1


def test_ia_en_panne_la_collecte_est_gardee_et_le_digest_rattrape_a_midi(con, lancer):
    assert not lancer(FausseIA(marche=False))
    assert con.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 1 and lancer.telegram.envoyes == []
    assert lancer(FausseIA(), JOUR + dt.timedelta(hours=6))
    assert len(lancer.telegram.envoyes) == 1


def test_une_tournee_de_nuit_ne_prend_pas_la_place_du_digest(con, lancer):
    assert lancer(FausseIA(), JOUR - dt.timedelta(hours=5)) and lancer.telegram.envoyes == []
    assert con.execute("SELECT COUNT(*) FROM tris").fetchone()[0] == 1
    assert lancer(FausseIA()) and len(lancer.telegram.envoyes) == 1


@pytest.mark.parametrize("minutes, attente", [(-20, 20 * 60), (5, None), (-120, None)])
def test_attendre_l_heure_sans_jamais_bloquer_longtemps(minutes, attente):
    huit_heures = dt.datetime.now().astimezone().replace(hour=8, minute=0, second=0, microsecond=0)
    siestes = []
    module.attendre(dt.time(8), lambda: huit_heures + dt.timedelta(minutes=minutes), siestes.append)
    assert siestes == ([attente] if attente else [])


# --- Allègement ---

def test_purger_garde_ce_qui_compte(con):
    def a(cle, **k):
        return Article(f"Sujet {cle}", f"https://b.bj/{cle}", cle, extrait="x" * 900, **{"publie_le": JOUR, **k})
    enregistrer(con, [Resultat(SOURCE, [a("alpha"), a("beta"), a("gamma", genre="annonce"), a("delta", publie_le=None), a("epsilon")])], JOUR)
    for cle, note in (("alpha", 8), ("beta", 1), ("gamma", 0), ("epsilon", 0)):
        con.execute("INSERT INTO tris SELECT id, ?, 0, titre, '', NULL, '' FROM articles WHERE cle = ?", (note, cle))
    con.execute("INSERT INTO selections SELECT '2026-12-16', 'tendances', 1, id, 't', 'r', 'p' FROM articles WHERE cle = 'epsilon'")
    con.commit()
    assert purger(con, JOUR + dt.timedelta(days=30)) == 0
    assert purger(con, JOUR + dt.timedelta(days=90)) == 1
    assert [x[0] for x in con.execute("SELECT cle FROM articles ORDER BY id")] == ["alpha", "gamma", "delta", "epsilon"]
    assert con.execute("SELECT MAX(LENGTH(extrait)) FROM articles").fetchone()[0] == 400
    assert con.execute("SELECT COUNT(*) FROM tris").fetchone()[0] == 3


# --- Synchronisation, avec de vrais dépôts Git locaux ---

def git(dossier, *args):
    subprocess.run(["git", "-C", str(dossier), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


def publier_veille(tmp_path, distant, texte):
    """Ce que fait GitHub Actions : la base seule, en un commit qui remplace le précédent."""
    envoi = tmp_path / f"envoi-{texte.decode()}"
    envoi.mkdir()
    git(envoi, "init", "-q", "-b", "veille")
    (envoi / "vigia.db").write_bytes(b"SQLite format 3\0" + texte)
    git(envoi, "add", "."), git(envoi, "commit", "-qm", "Veille"), git(envoi, "push", "-qf", str(distant), "veille")


@pytest.fixture
def depot(tmp_path, monkeypatch):
    for cle in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{cle}_NAME", "t")
        monkeypatch.setenv(f"GIT_{cle}_EMAIL", "t@t")
    distant, pc = tmp_path / "distant.git", tmp_path / "data"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(distant)], check=True)
    pc.mkdir()
    git(pc, "init", "-q", "-b", "main")
    (pc / "profil.md").write_text("étudiant", encoding="utf-8")
    (pc / ".gitignore").write_text("*.db\n")
    git(pc, "add", "."), git(pc, "commit", "-qm", "Début"), git(pc, "remote", "add", "origin", str(distant)), git(pc, "push", "-q", "origin", "main")
    publier_veille(tmp_path, distant, b"un")
    return tmp_path, distant, pc


def test_recevoir_la_veille_puis_seulement_si_elle_change(depot):
    tmp_path, distant, pc = depot
    (pc / "perso.db").write_bytes(b"mes favoris")
    assert synchro.synchroniser(pc) and (pc / "vigia.db").read_bytes().endswith(b"un")
    assert not synchro.synchroniser(pc)
    publier_veille(tmp_path, distant, b"deux")  # réécrit la branche
    assert synchro.synchroniser(pc) and (pc / "vigia.db").read_bytes().endswith(b"deux")
    assert (pc / "perso.db").read_bytes() == b"mes favoris"


def test_un_profil_modifie_est_envoye(depot):
    _, distant, pc = depot
    (pc / "profil.md").write_text("diplômé", encoding="utf-8")
    (pc / "mots.txt").write_text("Figma")
    synchro.synchroniser(pc)
    def lire(f):
        return subprocess.run(["git", "-C", str(distant), "show", f"main:{f}"], capture_output=True).stdout.decode()
    assert (lire("profil.md"), lire("mots.txt")) == ("diplômé", "Figma")


def test_hors_ligne_l_ancienne_veille_reste(depot):
    _, distant, pc = depot
    synchro.synchroniser(pc)
    git(pc, "remote", "set-url", "origin", str(distant) + "-absent")
    with pytest.raises(synchro.ErreurSynchro):
        synchro.synchroniser(pc)
    assert (pc / "vigia.db").read_bytes().endswith(b"un")


def test_sans_depot_prive_rien_a_faire(tmp_path):
    assert synchro.synchroniser(tmp_path) is False


# --- Fenêtre ---

def test_l_application_s_arrete_quand_la_page_se_ferme(tmp_path, monkeypatch):
    monkeypatch.setattr(bureau, "SANS_PAGE", 1)
    base = tmp_path / "vigia.db"
    ouvrir(base).close()
    vus = []

    def page(url):
        def lire():
            with urllib.request.urlopen(url + "api/presence", timeout=10) as r:
                vus.append(r.readline())
                base.write_bytes(base.read_bytes())  # une nouvelle collecte arrive
                while not (ligne := r.readline()).startswith(b"event"):
                    pass
                vus.append(ligne)
            # sortir du « with » ferme la page
        threading.Thread(target=lire, daemon=True).start()

    debut = time.monotonic()
    bureau.lancer(base, tmp_path / "perso.db", 8123, lambda: None, page)
    assert vus == [b"retry: 1000\n", b"event: veille\n"]
    assert 2 < time.monotonic() - debut < 15


def test_une_page_ouverte_garde_le_serveur(monkeypatch):
    monkeypatch.setattr(bureau, "SANS_PAGE", 0.1)
    presence = Presence()
    presence.pages = 1
    fil = threading.Thread(target=bureau.attendre_la_fermeture, args=(presence, 0.02), daemon=True)
    fil.start()
    fil.join(0.4)
    assert fil.is_alive()
    presence.pages, presence.derniere = 0, time.monotonic()
    fil.join(2)
    assert not fil.is_alive()


def test_un_autre_programme_occupe_le_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        occupe = s.getsockname()[1]
        assert bureau.choisir_port(occupe, patience=0) not in (None, occupe)


def test_un_second_lancement_montre_le_premier(tmp_path, monkeypatch):
    monkeypatch.setattr(bureau, "choisir_port", lambda port: None)
    vus = []
    bureau.lancer(tmp_path / "v.db", tmp_path / "p.db", 8123, lambda: None, vus.append)
    assert vus == ["http://127.0.0.1:8123/"]
