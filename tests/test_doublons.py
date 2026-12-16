"""Titres tirés de la collecte du 16 décembre 2026."""

from vigia.doublons import Fiche, mots, regrouper

FOND = [
    "Google to pay $1B, let schools opt out of AI mode", "Le Bénin généralise la lettre de voiture électronique",
    "Stack Overflow rachète une startup", "Le budget 2027 adopté par l'Assemblée nationale",
    "Build a Contact Book With Python", "Orange multiplie la capacité de son réseau Djoliba",
    "Une église transformée en maternité clandestine à Zè", "OpenAI's GPT-6.3 Astra is out",
    "Bénin : huit jours de Vodun Days à Ouidah", "Meta brings Muse to India",
]


# La rareté d'un mot n'a de sens que dans une base de taille réaliste : une collecte compte près de 1000 titres.
FOND += [f"sujet{i} detail{i}" for i in range(900)]


def classer(*titres, annonce=False):
    """Groupe de chaque (source, titre), au milieu d'articles sans rapport."""
    fiches = [Fiche(100 + i, t, f"fond{i}", f"F{i}", groupe=100 + i) for i, t in enumerate(FOND)]
    fiches += [Fiche(i, t, f"cle{i}", s, annonce) for i, (s, t) in enumerate(titres, 1)]
    return list(regrouper(fiches).values())


def test_meme_sujet_dans_deux_medias():
    assert classer(("TechCabal", "Egyptian fintech Bokra raises $7.4 million, eyes Nigerian expansion"),
                   ("Disrupt", "Egyptian Islamic fintech Bokra raises $7.4m pre-Series A round ahead of Nigeria launch")) == [1, 1]


def test_sujets_differents():
    assert classer(("A", "Maddyness lève des fonds"), ("B", "Les candidats au Bac 2027 ont jusqu'au 29 janvier")) == [1, 2]


def test_meme_tournure_dans_un_meme_media():
    assert classer(("24h", "5 ans de prison ferme pour le commissaire Delcoz Kindjanhoundé"),
                   ("24h", "5 ans de prison ferme pour le tiktokeur « Le Russe »")) == [1, 2]


def test_deux_annonces_d_un_meme_site_restent_separees():
    assert classer(("BSM", "Commerciaux terrain (H/F)"), ("BSM", "Commerciaux terrain (H/F)"), annonce=True) == [1, 2]


def test_une_annonce_reprise_par_deux_sites():
    assert classer(("OFA", "The 2027 GCSP Prize for Transformative Futures in Peace and Security."),
                   ("OD", "GCSP Prize for Transformative Futures in Peace and Security 2027"), annonce=True) == [1, 1]


def test_meme_adresse_meme_groupe_quel_que_soit_le_titre():
    fiches = [Fiche(1, "Gemini Titanium", "x", "HN"), Fiche(2, "Tout autre chose", "x", "Blog")]
    assert regrouper(fiches) == {1: 1, 2: 1}


def test_un_nouvel_article_rejoint_un_groupe_existant_sans_le_renumeroter():
    fiches = [Fiche(5, "Sandflow lance Dust 9B, son modèle 3D", "a", "A", groupe=3),
              Fiche(9, "Le modèle Dust 9B de Sandflow génère des objets 3D", "b", "B")]
    fiches += [Fiche(100 + i, t, f"f{i}", f"F{i}", groupe=100 + i) for i, t in enumerate(FOND)]
    assert regrouper(fiches) == {9: 3}


def test_mots_ignore_dates_et_accents():
    assert mots("Le Journal Afrique du mercredi 16 décembre 2026 : élèves") == ["journal", "afrique", "mercredi", "eleve"]
