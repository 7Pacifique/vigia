import httpx2  # installé avec openai
import openai
import pytest

from vigia import ia as module
from vigia.ia import ENTIER, IA, TEXTE, IAIndisponible, liste, objet

SCHEMA = objet(sujets=liste(objet(numero=ENTIER, titre=TEXTE)))
BON = '{"sujets": [{"numero": 1, "titre": "ok"}]}'


def erreur(code: int, **entetes):
    r = httpx2.Response(code, headers=entetes, request=httpx2.Request("POST", "https://x"))
    return {429: openai.RateLimitError, 503: openai.InternalServerError, 401: openai.AuthenticationError}[code](
        "refus sk-secret", response=r, body=None)


class FauxClient:
    def __init__(self, *reponses):
        self.reponses, self.appels = list(reponses), 0
        self.chat = self.completions = self

    def create(self, **_):
        self.appels += 1
        r = self.reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        message = type("M", (), {"content": r})
        return type("R", (), {"choices": [type("C", (), {"message": message})]})


@pytest.fixture
def siestes(monkeypatch):
    faites = []
    monkeypatch.setattr(module.time, "sleep", faites.append)
    return faites


def brancher(*clients) -> IA:
    ia = IA.__new__(IA)
    ia.clients = [(nom, c, "modele", {}) for nom, c in zip(("groq", "gemini"), clients)]
    return ia


def test_patiente_quand_l_attente_est_courte(siestes):
    groq = FauxClient(erreur(429, **{"retry-after": "12"}), BON)
    assert brancher(groq).demander("", "", SCHEMA)["sujets"][0]["titre"] == "ok"
    assert siestes == [13]


def test_passe_a_gemini_quand_le_quota_du_jour_est_epuise(siestes):
    groq, gemini = FauxClient(erreur(429, **{"retry-after": "3000"})), FauxClient(BON)
    assert brancher(groq, gemini).demander("", "", SCHEMA)
    assert (groq.appels, gemini.appels, siestes) == (1, 1, [])


@pytest.mark.parametrize("mauvaise", ["pas du json", '{"sujets": [{"numero": "1", "titre": "x"}]}', '{"autre": 1}', '{"sujets": [{"numero": 1}]}'])
def test_une_reponse_mal_formee_est_refusee(siestes, mauvaise):
    gemini = FauxClient(BON)
    assert brancher(FauxClient(mauvaise), gemini).demander("", "", SCHEMA)
    assert gemini.appels == 1


def test_le_message_d_erreur_ne_montre_jamais_la_cle(siestes):
    with pytest.raises(IAIndisponible) as e:
        brancher(FauxClient(erreur(401)), FauxClient(*[erreur(503)] * 3)).demander("", "", SCHEMA)
    assert "sk-secret" not in str(e.value) and "clé API refusée" in str(e.value)
