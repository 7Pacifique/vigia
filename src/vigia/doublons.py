"""Regrouper les articles qui parlent du même sujet.

Deux titres se ressemblent s'ils partagent des mots rares : « Titanium » pèse
bien plus que « nouveau ». C'est une similarité cosinus sur des poids TF-IDF.
Les articles en deux langues différentes ne sont pas rapprochés ici.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .lecture import sans_accents

# Seuils réglés sur une vraie collecte de 955 articles (16 décembre 2026).
SEUIL = 0.4
# Un même média réutilise ses tournures (« 5 ans de prison ferme pour… ») : il faut plus de preuves.
SEUIL_MEME_SOURCE = 0.6
MOTS_COMMUNS_MIN = 2

VIDES = set("""
a ai ainsi alors apres au aucun aussi autre aux avant avec avoir bien c ca car ce cela ces cet cette ceux chez ci comme
comment contre d dans de depuis des deux dit doit donc du elle elles en encore entre es est et etait etre eu eux face
fait faut font ici il ils j je jusqu l la le les leur leurs lors lui m ma mais meme mes moins mon n ne ni non nos notre
nous on ont ou par parce pas peut plus pour pourquoi pres qu quand que quel quelle quelles quels qui quoi s sa sans se
selon ses si son sont sous sur t ta te tes toi ton tous tout toute toutes tres tu un une va vers veut via voici vos
votre vous y
about after all an and any are as at be been before but by can could did do does for from get had has have he her here
his how i if in into is it its just may me more most my new no not now of off one or our out over she should so some
than that the their them then there these they this to up us was we were what when where which while who why will with
would you your
""".split())


MOIS = ("janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre "
        "january february march april may june july august september october november december").replace(" ", "|")
DATE = re.compile(rf"\b(\d{{1,2}}(er)? ({MOIS})( \d{{4}})?|({MOIS}) \d{{1,2}},? \d{{4}})\b")


def mots(titre: str) -> list[str]:
    """Mots utiles d'un titre : sans accents, dates, mots vides ni pluriel."""
    plat = sans_accents(titre)
    trouves = []
    for mot in re.findall(r"[a-z0-9]+(?:\.[0-9]+)*", DATE.sub(" ", plat)):
        if mot in VIDES or (len(mot) == 1 and not mot.isdigit()):
            continue
        trouves.append(mot[:-1] if len(mot) > 3 and mot[-1] in "sx" and not mot.endswith("ss") else mot)
    return trouves


@dataclass
class Fiche:
    """Ce qu'il faut savoir d'un article pour le comparer."""

    id: int
    titre: str
    cle: str
    source: str
    annonce: bool = False
    groupe: int | None = None  # None : article à classer


def regrouper(fiches: list[Fiche]) -> dict[int, int]:
    """Groupe de chaque article à classer. Un groupe porte l'id de son premier article."""
    sacs = {f.id: set(mots(f.titre)) for f in fiches}
    frequence = Counter(m for sac in sacs.values() for m in sac)
    poids = {m: math.log((len(fiches) + 1) / n) for m, n in frequence.items()}
    normes = {i: math.sqrt(sum(poids[m] ** 2 for m in sac)) for i, sac in sacs.items()}

    membres: dict[int, list[Fiche]] = defaultdict(list)
    par_cle: dict[str, int] = {}
    par_mot: dict[str, set[int]] = defaultdict(set)  # mot -> groupes qui le contiennent

    def ranger(f: Fiche, groupe: int) -> None:
        membres[groupe].append(f)
        par_cle.setdefault(f.cle, groupe)
        for m in sacs[f.id]:
            par_mot[m].add(groupe)

    for f in fiches:
        if f.groupe is not None:
            ranger(f, f.groupe)

    def proche(a: Fiche, b: Fiche) -> float:
        communs = sacs[a.id] & sacs[b.id]
        if len(communs) < MOTS_COMMUNS_MIN:
            return 0.0
        return sum(poids[m] ** 2 for m in communs) / (normes[a.id] * normes[b.id])

    def ressemblance(f: Fiche, groupe: int) -> float:
        """Entre 0 et 1 ; 0 si l'article n'a pas sa place dans le groupe."""
        autres = membres[groupe]
        if autres[0].annonce != f.annonce:
            return 0.0
        # Deux annonces d'un même site sont deux offres, même si leurs titres se ressemblent.
        if f.annonce and any(a.source == f.source for a in autres):
            return 0.0
        # Moyenne, et non maximum : évite qu'un groupe dérive de proche en proche.
        note = sum(proche(f, a) for a in autres) / len(autres)
        seuil = SEUIL_MEME_SOURCE if all(a.source == f.source for a in autres) else SEUIL
        return note if note >= seuil else 0.0

    classement = {}
    for f in fiches:
        if f.groupe is not None:
            continue
        groupe = par_cle.get(f.cle)
        if groupe is None:
            candidats = {g for m in sacs[f.id] for g in par_mot[m]}
            notes = [(ressemblance(f, g), -g) for g in candidats]
            note, oppose = max(notes, default=(0.0, 0))
            groupe = -oppose if note else f.id
        ranger(f, groupe)
        classement[f.id] = groupe
    return classement
