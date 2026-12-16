"""Lire la liste des sources (fichier TOML)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

THEMES = ("ia", "dev", "afrique", "opportunites", "business", "creation", "tendances")
TYPES = ("rss", "liens", "trends", "devpost", "hackernews", "github", "wikipedia")


class ErreurSources(ValueError):
    """La liste des sources est mal écrite."""


@dataclass(frozen=True)
class Source:
    theme: str
    nom: str
    url: str
    type: str = "rss"
    motif: str = ""  # type « liens » : les liens à suivre
    # Expressions régulières lues sur le titre, puis le texte à la ligne suivante : « ^.*mot » vise le titre seul.
    garder: str = ""  # ne garder que ce qui correspond
    exclure: str = ""  # ignorer ce qui correspond

    @property
    def site(self) -> str:
        return urlsplit(self.url).netloc


def lire_reglages(fichier: str | Path) -> dict:
    """Section [reglages] du fichier de sources. À appeler après lire_sources, qui vérifie le fichier."""
    return tomllib.loads(Path(fichier).read_text(encoding="utf-8")).get("reglages", {})


def lire_sources(fichier: str | Path) -> list[Source]:
    try:
        donnees = tomllib.loads(Path(fichier).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ErreurSources(f"Fichier de sources introuvable : {fichier}") from None
    except tomllib.TOMLDecodeError as e:
        raise ErreurSources(f"{fichier} est mal écrit : {e}") from None
    sources = []
    for i, bloc in enumerate(donnees.get("source", []), 1):
        try:
            s = Source(**bloc)
        except TypeError as e:
            raise ErreurSources(f"Source n° {i} ({bloc.get('nom', 'sans nom')}) : {e}") from None
        if s.theme not in THEMES:
            raise ErreurSources(f"{s.nom} : thème inconnu « {s.theme} ». Choix : {', '.join(THEMES)}")
        if s.type not in TYPES:
            raise ErreurSources(f"{s.nom} : type inconnu « {s.type} ». Choix : {', '.join(TYPES)}")
        if s.type == "liens" and not s.motif:
            raise ErreurSources(f"{s.nom} : une source « liens » a besoin d'un « motif »")
        for champ in (s.motif, s.garder, s.exclure):
            try:
                re.compile(champ)
            except re.error as e:
                raise ErreurSources(f"{s.nom} : expression régulière invalide « {champ} » ({e})") from None
        sources.append(s)
    noms = [s.nom for s in sources]
    if doubles := {n for n in noms if noms.count(n) > 1}:
        raise ErreurSources(f"Noms de source en double : {', '.join(sorted(doubles))}")
    if not sources:
        raise ErreurSources(f"Aucune source dans {fichier}")
    return sources
