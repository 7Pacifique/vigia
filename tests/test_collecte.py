import datetime as dt
from pathlib import Path

import pytest
import requests

from vigia import collecte
from vigia.collecte import collecter, completer
from vigia.lecture import UTC
from vigia.sources import ErreurSources, Source, lire_sources

JOUR = dt.datetime(2026, 12, 16, 12, tzinfo=UTC)
FLUX = b'<rss version="2.0"><channel><title>T</title><item><title>Ok</title><link>https://b.bj/1</link></item></channel></rss>'


def test_une_source_en_panne_n_arrete_pas_les_autres(monkeypatch):
    monkeypatch.setattr(collecte, "PAUSE_DEFAUT", 0)

    def telecharger(url):
        if "panne" in url:
            raise requests.ConnectTimeout()
        return b"pas du xml" if "casse" in url else FLUX

    sources = [Source("ia", n, f"https://site.bj/{n}") for n in ("panne", "casse", "bon")]
    panne, casse, bon = collecter(sources, JOUR, telecharger)
    assert "injoignable" in panne.erreur and "RSS" in casse.erreur
    assert [a.titre for a in bon.articles] == ["Ok"] and not bon.erreur


def test_un_site_deborde_a_droit_a_un_second_essai(monkeypatch):
    codes = iter([429, 200])

    def get(url, **_):
        r = requests.Response()
        r.status_code, r._content = next(codes), b"contenu"
        return r

    monkeypatch.setattr(collecte.requests, "get", get)
    assert collecte.telecharger("https://a.bj", attente=0) == b"contenu"


def test_dates_variables():
    assert completer("a/{il_y_a_7_jours}/{avant_hier}", JOUR) == "a/2026-12-09/2026/12/14"


def test_la_liste_fournie_est_valide():
    assert len(lire_sources(Path(__file__).parents[1] / "sources.exemple.toml")) >= 80


@pytest.mark.parametrize("bloc, message", [
    ('theme = "sport"\nnom = "X"\nurl = "u"', "thème inconnu"),
    ('theme = "ia"\nnom = "X"', "Source n° 1"),
    ('theme = "ia"\nnom = "X"\nurl = "u"\ntype = "liens"', "motif"),
    ('theme = "ia"\nnom = "X"\nurl = "u"\nexclure = "("', "expression régulière"),
])
def test_une_source_mal_ecrite_est_expliquee(tmp_path, bloc, message):
    f = tmp_path / "s.toml"
    f.write_text(f"[[source]]\n{bloc}\n", encoding="utf-8")
    with pytest.raises(ErreurSources, match=message):
        lire_sources(f)
