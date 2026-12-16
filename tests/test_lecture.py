import datetime as dt
import json

import pytest

from vigia.lecture import UTC, lire, normaliser_url
from vigia.sources import Source

MAINTENANT = dt.datetime(2026, 12, 16, 12, tzinfo=UTC)


def rss(*items: str) -> bytes:
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>{"".join(items)}</channel></rss>'.encode()


def item(titre="Titre", lien="https://a.bj/1", date="Wed, 16 Dec 2026 08:00:00 GMT", reste="") -> str:
    return f"<item><title>{titre}</title><link>{lien}</link><pubDate>{date}</pubDate>{reste}</item>"


def test_rss_nettoie_le_html():
    [a] = lire(Source("ia", "S", "https://a.bj/feed"), rss(item(reste="<description>&lt;p&gt;Du  &lt;b&gt;gras&lt;/b&gt;&lt;/p&gt;</description>")), MAINTENANT)
    assert (a.titre, a.extrait, a.genre) == ("Titre", "Du gras", "article")
    assert a.publie_le == dt.datetime(2026, 12, 16, 8, tzinfo=UTC)


def test_une_date_future_est_ramenee_a_maintenant():
    [a] = lire(Source("ia", "S", "https://a.bj/feed"), rss(item(date="Fri, 25 Dec 2026 08:00:00 GMT")), MAINTENANT)
    assert a.publie_le == MAINTENANT


def test_google_news_separe_le_media_du_titre():
    [a] = lire(Source("afrique", "G", "https://news.google.com/rss/search?q=x"),
               rss(item("Un accord - enfin - Le Monde", reste='<source url="https://lemonde.fr">Le Monde</source>')), MAINTENANT)
    assert (a.titre, a.editeur) == ("Un accord - enfin", "Le Monde")


def test_une_page_html_n_est_pas_un_flux():
    with pytest.raises(ValueError, match="pas un flux RSS"):
        lire(Source("ia", "S", "https://a.bj/feed"), b"<html><body>Maintenance</body></html>", MAINTENANT)


def test_un_flux_vide_est_accepte():
    assert lire(Source("ia", "S", "https://a.bj/feed"), rss(), MAINTENANT) == []


PAGE = """<html><body><a href="/contact">Contact</a><div>
<div class="carte"><span>Expiré</span><h3>Ancien poste</h3><a href="/opportunite/1/ancien">En savoir plus</a></div>
<div class="carte"><span>18 déc. 2026</span><h3>Développeur Python</h3><a href="/opportunite/2/dev">En savoir plus</a></div>
</div></body></html>"""


def test_page_sans_flux_lit_la_carte_autour_du_lien():
    s = Source("opportunites", "ASIN", "https://asin.bj/offres/", "liens", motif=r"/opportunite/\d+/")
    articles = lire(s, PAGE.encode(), MAINTENANT)
    assert [a.titre for a in articles] == ["Ancien poste", "Développeur Python"]
    assert articles[1].url == "https://asin.bj/opportunite/2/dev"
    assert articles[1].extrait == "18 déc. 2026 Développeur Python En savoir plus"


def test_exclure_ignore_les_annonces_expirees():
    s = Source("opportunites", "ASIN", "https://asin.bj/offres/", "liens", motif=r"/opportunite/\d+/", exclure="Expiré")
    assert [a.titre for a in lire(s, PAGE.encode(), MAINTENANT)] == ["Développeur Python"]


def test_filtrer_les_offres_par_lieu_et_par_titre():
    s = Source("opportunites", "W", "https://w.com/jobs.rss", garder="Lieu accepté : .*Anywhere", exclure=r"(?i)^.*\bsenior\b")
    offres = rss(item("Designer", "https://w.com/1", reste="<region>Anywhere in the World</region><description>Avec un senior</description>"),
                 item("Senior Designer", "https://w.com/2", reste="<region>Anywhere in the World</region>"),
                 item("Designer US", "https://w.com/3", reste="<region>USA Only</region>"))
    assert [a.titre for a in lire(s, offres, MAINTENANT)] == ["Designer"]


def test_wikipedia_ecarte_les_pages_de_service():
    pages = [{"article": "Spécial:Recherche", "views": 9}, {"article": "Lee_Majors", "views": 5}]
    contenu = json.dumps({"items": [{"project": "fr.wikipedia", "year": "2026", "month": "12", "day": "14", "articles": pages}]})
    [a] = lire(Source("tendances", "W", "https://w.org", "wikipedia"), contenu.encode(), MAINTENANT)
    assert (a.titre, a.mesure, a.genre) == ("Lee Majors", 5, "tendance")


def test_une_api_qui_change_donne_une_erreur_claire():
    with pytest.raises(ValueError, match="réponse inattendue"):
        lire(Source("tendances", "H", "https://h.org", "hackernews"), b'{"message": "bloque"}', MAINTENANT)


def test_normaliser_url():
    assert normaliser_url("http://www.A.bj/x/?utm_source=rss&id=3#haut") == "https://a.bj/x?id=3"
    assert normaliser_url("https://youtube.com/watch?v=a") != normaliser_url("https://youtube.com/watch?v=b")
