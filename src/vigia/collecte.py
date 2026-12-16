"""Interroger les sources, site par site, sans s'arrêter si l'une est en panne."""

from __future__ import annotations

import datetime as dt
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import requests

from .lecture import UTC, Article, lire
from .sources import Source

ENTETES = {"User-Agent": "Mozilla/5.0 (compatible; Vigia/0.1; lecteur RSS)"}
DELAI = 25  # secondes avant d'abandonner une requête
PAUSE = {"news.google.com": 5.0}  # secondes entre deux requêtes au même site
PAUSE_DEFAUT = 0.5
REESSAYER = {429, 500, 502, 503, 504}


@dataclass
class Resultat:
    source: Source
    articles: list[Article] = field(default_factory=list)
    erreur: str = ""


def completer(url: str, maintenant: dt.datetime) -> str:
    """Remplace les dates variables d'une adresse."""
    jour = maintenant.date()
    return (url.replace("{il_y_a_7_jours}", (jour - dt.timedelta(days=7)).isoformat())
               .replace("{avant_hier}", (jour - dt.timedelta(days=2)).strftime("%Y/%m/%d")))


def telecharger(url: str, attente: float = 10) -> bytes:
    """Contenu d'une page. Un second essai si le site est débordé ou trop lent."""
    for essai in (1, 2):
        try:
            r = requests.get(url, headers=ENTETES, timeout=DELAI)
            if r.status_code in REESSAYER and essai == 1:
                time.sleep(attente)
                continue
            r.raise_for_status()
            return r.content
        except (requests.Timeout, requests.ConnectionError):
            if essai == 2:
                raise
            time.sleep(attente)
    raise AssertionError("inaccessible")


def collecter(sources: list[Source], maintenant: dt.datetime | None = None, telecharger=telecharger) -> list[Resultat]:
    maintenant = maintenant or dt.datetime.now(UTC)
    par_site = defaultdict(list)
    for s in sources:
        par_site[s.site].append(s)

    def un_site(groupe: list[Source]) -> list[Resultat]:
        resultats = []
        for i, s in enumerate(groupe):
            if i:
                time.sleep(PAUSE.get(s.site, PAUSE_DEFAUT))
            try:
                articles = lire(s, telecharger(completer(s.url, maintenant)), maintenant)
                resultats.append(Resultat(s, articles))
            except requests.HTTPError as e:
                resultats.append(Resultat(s, erreur=f"le site répond {e.response.status_code}"))
            except requests.RequestException as e:
                resultats.append(Resultat(s, erreur=f"site injoignable ({type(e).__name__})"))
            except Exception as e:  # une source cassée ne doit jamais arrêter les autres
                resultats.append(Resultat(s, erreur=str(e) or type(e).__name__))
        return resultats

    with ThreadPoolExecutor(12) as pool:
        trouves = {r.source.nom: r for lot in pool.map(un_site, par_site.values()) for r in lot}
    return [trouves[s.nom] for s in sources]
