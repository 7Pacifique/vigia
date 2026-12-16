"""Retrouver une date limite dans une annonce, et vérifier celle que l'IA a lue."""

from __future__ import annotations

import datetime as dt
import re

from .lecture import sans_accents

MOIS = [
    ("janvier", "january", "janv", "jan"), ("fevrier", "february", "fevr", "fev", "feb"), ("mars", "march", "mar"),
    ("avril", "april", "avr", "apr"), ("mai", "may"), ("juin", "june", "jun"), ("juillet", "july", "juil", "jul"),
    ("aout", "august", "aug"), ("septembre", "september", "sept", "sep"), ("octobre", "october", "oct"),
    ("novembre", "november", "nov"), ("decembre", "december", "dec"),
]
INDICE = re.compile(
    r"deadline|date limite|apply by|closing date|clôture|avant le|au plus tard|jusqu.au|inscriptions|"
    r"submission|expire|\bJ-\d|until|no later than", re.I)


def passage(extrait: str, debut: int = 450, autour: int = 110) -> str:
    """Le début de l'annonce, plus ce qui entoure les mots qui annoncent une échéance."""
    morceaux = [extrait[:debut]]
    for m in list(INDICE.finditer(extrait, debut))[:3]:
        morceaux.append(extrait[max(debut, m.start() - 30):m.end() + autour])
    return " … ".join(morceaux)


NOMS = {nom: i for i, noms in enumerate(MOIS, 1) for nom in noms}
_M = "|".join(sorted(NOMS, key=len, reverse=True))
ECHEANCE = re.compile(
    rf"(?:deadline|date limite[a-z ]{{0,30}}|closing date|apply by|avant le|au plus tard le)\W{{0,4}}(?:(?:\w+day|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche),? )?"
    rf"(?:(?P<j1>\d{{1,2}})(?:er|st|nd|rd|th)? (?P<m1>{_M})|(?P<m2>{_M})\.? (?P<j2>\d{{1,2}})(?:st|nd|rd|th)?),? (?P<an>20\d\d)")


def trouver(texte: str) -> dt.date | None:
    """Échéance écrite en toutes lettres (« Deadline: January 15, 2027 »), quand l'IA ne l'a pas relevée."""
    if not (m := ECHEANCE.search(sans_accents(texte))):
        return None
    try:
        return dt.date(int(m["an"]), NOMS[m["m1"] or m["m2"]], int(m["j1"] or m["j2"]))
    except ValueError:
        return None


def verifier(valeur: str, texte: str) -> dt.date | None:
    """La date donnée par l'IA, seulement si son jour et son mois sont écrits dans le texte."""
    try:
        jour = dt.date.fromisoformat(valeur)
    except ValueError:
        return None
    plat = sans_accents(texte)
    noms = "|".join(MOIS[jour.month - 1])
    j = rf"0?{jour.day}(?:er|st|nd|rd|th)?"
    ecritures = (
        rf"\b{j}(?: of)?[ .]*(?:{noms})\b",
        rf"\b(?:{noms})\.? {j}\b",
        rf"\b0?{jour.day}[/.-]0?{jour.month}[/.-](?:{jour.year}|{jour.year % 100:02})\b",
        rf"\b{jour.isoformat()}\b",
    )
    return jour if any(re.search(e, plat) for e in ecritures) else None
