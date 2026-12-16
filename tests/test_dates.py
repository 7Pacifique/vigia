import datetime as dt

import pytest

from vigia.dates import passage, trouver, verifier


@pytest.mark.parametrize("texte", [
    "Deadline: January 4, 2027", "avant le 4 janvier 2027", "le 04/01/2027", "Nov 11, 2026 - Jan 4, 2027", "by 4th of January"])
def test_date_ecrite_dans_le_texte(texte):
    assert verifier("2027-01-04", texte) == dt.date(2027, 1, 4)


@pytest.mark.parametrize("valeur, texte", [
    ("2027-01-04", "Deadline: January 14, 2027"), ("2027-01-04", "Aucune date"), ("", "4 janvier"), ("2027-02-30", "30 février")])
def test_date_inventee_ou_invalide(valeur, texte):
    assert verifier(valeur, texte) is None


def test_trouver_sans_l_ia():
    assert trouver("Deadline: January 15, 2027 Applications are open") == dt.date(2027, 1, 15)
    assert trouver("Candidature avant le mardi 15 décembre 2026.") == dt.date(2026, 12, 15)
    assert trouver("Publié le 3 mars 2026") is None


def test_passage_garde_l_echeance_placee_loin():
    texte = "Présentation. " * 60 + "Date limite : 18 décembre 2026. " + "Suite. " * 60
    assert "18 décembre 2026" in passage(texte) and len(passage(texte)) < 800
