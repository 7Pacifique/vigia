"""Transformer la réponse d'une source en articles, sans accès réseau."""

from __future__ import annotations

import calendar
import datetime as dt
import html
import json
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

import feedparser
from bs4 import BeautifulSoup

from .sources import Source

UTC = dt.timezone.utc
EXTRAIT_MAX = 2000
TRACEURS = re.compile(r"^(utm_.*|fbclid|gclid|at_(medium|campaign|format)|mc_[ce]id|xtor)$")


@dataclass
class Article:
    titre: str
    url: str
    cle: str  # identifie l'article dans sa source
    genre: str = "article"  # article, video, annonce, depot ou tendance
    extrait: str = ""
    editeur: str = ""  # média d'origine, quand la source est un agrégateur
    publie_le: dt.datetime | None = None
    mesure: int | None = None  # vues, points, étoiles ou recherches


def nettoyer(texte: str) -> str:
    """Retire le HTML et les espaces en trop."""
    if "<" in texte:
        texte = BeautifulSoup(texte, "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", html.unescape(texte)).strip()


def sans_accents(texte: str) -> str:
    """En minuscules et sans accents, pour comparer."""
    return "".join(c for c in unicodedata.normalize("NFKD", texte.lower()) if not unicodedata.combining(c))


def normaliser_url(url: str) -> str:
    """Même page, même adresse : sans traceurs, ni « www », ni barre finale."""
    p = urlsplit(url.strip())
    requete = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACEURS.match(k)])
    hote = p.netloc.lower().removeprefix("www.")
    return urlunsplit(("https", hote, p.path.rstrip("/"), requete, ""))


def lire(source: Source, contenu: bytes, maintenant: dt.datetime) -> list[Article]:
    """Articles d'une réponse. Lève ValueError si elle n'a pas la forme attendue."""
    lecteur = {"rss": _rss, "trends": _trends, "liens": _liens}.get(source.type)
    try:
        if lecteur:
            articles = lecteur(source, contenu, maintenant)
        else:
            articles = API[source.type](json.loads(contenu), maintenant)
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise ValueError(f"réponse inattendue ({type(e).__name__} : {e})") from e
    if source.garder:
        articles = [a for a in articles if re.search(source.garder, f"{a.titre}\n{a.extrait}")]
    if source.exclure:
        articles = [a for a in articles if not re.search(source.exclure, f"{a.titre}\n{a.extrait}")]
    # Une même page peut citer deux fois le même article.
    return list({a.cle: a for a in articles if a.titre}.values())


def _date(entree) -> dt.datetime | None:
    d = entree.get("published_parsed") or entree.get("updated_parsed")
    return dt.datetime.fromtimestamp(calendar.timegm(d), UTC) if d else None


def _entrees(contenu: bytes):
    flux = feedparser.parse(contenu)
    if not flux.entries and not flux.version:
        raise ValueError("ce n'est pas un flux RSS")
    return flux.entries


def _rss(source: Source, contenu: bytes, maintenant: dt.datetime) -> list[Article]:
    google = source.site == "news.google.com"
    articles = []
    for e in _entrees(contenu):
        if not e.get("link"):
            continue
        titre, editeur = nettoyer(e.get("title", "")), ""
        textes = [c.get("value", "") for c in e.get("content", [])] + [e.get("summary", "")]
        extrait = next((t for t in map(nettoyer, textes) if t), "")
        if google:
            # Google News ajoute « - Média » au titre et n'a pas de vrai résumé.
            editeur = nettoyer(e.get("source", {}).get("title", ""))
            titre, extrait = titre.removesuffix(f" - {editeur}"), ""
        if lieu := e.get("region"):  # offres d'emploi : pays acceptés
            extrait = f"Lieu accepté : {nettoyer(lieu)}. {extrait}"
        publie = _date(e)
        vues = e.get("media_statistics", {}).get("views")
        genre = "video" if source.site.endswith("youtube.com") else "annonce" if source.theme == "opportunites" else "article"
        articles.append(Article(
            titre=titre, url=e.link, cle=normaliser_url(e.link), genre=genre, extrait=extrait[:EXTRAIT_MAX],
            editeur=editeur, publie_le=min(publie, maintenant) if publie else None, mesure=int(vues) if vues else None,
        ))
    return articles


def _trends(source: Source, contenu: bytes, maintenant: dt.datetime) -> list[Article]:
    pays = dict(parse_qsl(urlsplit(source.url).query)).get("geo", "")
    articles = []
    for e in _entrees(contenu):
        titre = nettoyer(e.title)
        articles.append(Article(
            titre=titre, url=f"https://trends.google.com/trends/explore?geo={pays}&q={quote(titre)}",
            cle=f"trends:{pays}:{titre.lower()}", genre="tendance", extrait=nettoyer(e.get("ht_news_item_title", "")),
            publie_le=_date(e), mesure=int(re.sub(r"\D", "", e.get("ht_approx_traffic", "")) or 0) or None,
        ))
    return articles


def _liens(source: Source, contenu: bytes, maintenant: dt.datetime) -> list[Article]:
    """Page sans flux : une annonce par lien, avec le texte de la carte qui l'entoure."""
    page = BeautifulSoup(contenu, "html.parser")
    motif = re.compile(source.motif)
    trouves = {}
    for a in page.find_all("a", href=motif):
        trouves.setdefault(urljoin(source.url, a["href"]), a)
    articles = []
    for url, lien in trouves.items():
        carte = lien
        # On remonte tant que le bloc ne parle que de cette annonce.
        for parent in lien.parents:
            if parent.name in ("body", "main", "html", "[document]"):
                break
            if {urljoin(source.url, x["href"]) for x in parent.find_all("a", href=motif)} != {url}:
                break
            carte = parent
        intitule = carte.find(re.compile(r"^h[1-6]$"))
        texte = nettoyer(carte.get_text(" "))
        titre = nettoyer(intitule.get_text(" ")) if intitule else nettoyer(lien.get_text(" "))
        articles.append(Article(titre=titre[:200], url=url, cle=normaliser_url(url), genre="annonce", extrait=texte[:EXTRAIT_MAX]))
    return articles


def lire_page(contenu: bytes) -> str:
    """Le texte principal d'une page d'article : ses paragraphes, sans menus ni boutons."""
    page = BeautifulSoup(contenu, "html.parser")
    for inutile in page(["script", "style", "nav", "header", "footer", "aside", "form"]):
        inutile.decompose()
    corps = page.find("article") or page.find("main") or page
    paragraphes = [nettoyer(p.get_text(" ")) for p in corps.find_all(["p", "li"])]
    return " ".join(p for p in paragraphes if len(p) >= 60)[:EXTRAIT_MAX]


def _devpost(reponse: dict, maintenant: dt.datetime) -> list[Article]:
    return [
        Article(
            titre=nettoyer(h["title"]), url=h["url"], cle=normaliser_url(h["url"]), genre="annonce",
            extrait=f"Hackathon. Inscriptions : {h['submission_period_dates']}. Lieu : {h['displayed_location']['location']}.",
        )
        for h in reponse["hackathons"]
    ]


def _hackernews(reponse: dict, maintenant: dt.datetime) -> list[Article]:
    articles = []
    for h in reponse["hits"]:
        discussion = f"https://news.ycombinator.com/item?id={h['objectID']}"
        articles.append(Article(
            titre=nettoyer(h["title"]), url=h.get("url") or discussion, cle=normaliser_url(h.get("url") or discussion),
            publie_le=dt.datetime.fromtimestamp(h["created_at_i"], UTC), mesure=h["points"],
            extrait=f"{h.get('num_comments') or 0} commentaires sur Hacker News : {discussion}",
        ))
    return articles


def _github(reponse: dict, maintenant: dt.datetime) -> list[Article]:
    return [
        Article(
            titre=r["full_name"], url=r["html_url"], cle=normaliser_url(r["html_url"]), genre="depot",
            extrait=nettoyer(r["description"] or "")[:EXTRAIT_MAX],
            publie_le=dt.datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")), mesure=r["stargazers_count"],
        )
        for r in reponse["items"]
    ]


def _wikipedia(reponse: dict, maintenant: dt.datetime) -> list[Article]:
    jour = reponse["items"][0]
    date = dt.datetime(int(jour["year"]), int(jour["month"]), int(jour["day"]), tzinfo=UTC)
    # « Spécial:Recherche », « Wikipédia:Accueil » : pages de service, pas des sujets.
    pages = [p for p in jour["articles"] if ":" not in p["article"]][:20]
    articles = []
    for p in pages:
        url = f"https://{jour['project']}.org/wiki/{quote(p['article'])}"
        articles.append(Article(titre=p["article"].replace("_", " "), url=url, cle=normaliser_url(url),
                                genre="tendance", publie_le=date, mesure=p["views"]))
    return articles


API = {"devpost": _devpost, "hackernews": _hackernews, "github": _github, "wikipedia": _wikipedia}
