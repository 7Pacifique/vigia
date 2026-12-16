"""Interroge Groq et, s'il échoue, Gemini.

Les deux services acceptent le format d'OpenAI : une seule bibliothèque suffit,
seule l'adresse change.
"""

from __future__ import annotations

import json
import logging
import os
import time

import openai

journal = logging.getLogger(__name__)

GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai/"
# (nom, clé, adresse, modèle par défaut, réglages propres), dans l'ordre d'essai.
# Le second modèle Gemini sert quand le premier est débordé : leurs pannes sont séparées.
FOURNISSEURS = [
    ("groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b", {"reasoning_effort": "low"}),
    ("gemini", "GEMINI_API_KEY", GEMINI, "gemini-3.5-flash-lite", {}),
    ("gemini_secours", "GEMINI_API_KEY", GEMINI, "gemini-3.1-flash-lite", {}),
]
# Groq gratuit : 8 000 jetons par minute. S'il demande de patienter plus longtemps, on passe à Gemini.
ATTENTE_MAX = 65
ESSAIS = 3


class IAIndisponible(Exception):
    """Aucun fournisseur n'a répondu. Le message peut être montré à l'utilisateur."""


def objet(**champs) -> dict:
    """Schéma JSON d'un objet dont tous les champs sont obligatoires."""
    return {"type": "object", "properties": champs, "required": list(champs), "additionalProperties": False}


def liste(element: dict) -> dict:
    return {"type": "array", "items": element}


TEXTE, ENTIER, OUI_NON = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}


class IA:
    def __init__(self):
        self.clients = []
        for nom, variable, adresse, modele, reglages in FOURNISSEURS:
            if cle := os.getenv(variable, "").strip():
                client = openai.OpenAI(api_key=cle, base_url=adresse, timeout=60, max_retries=0)
                self.clients.append((nom, client, os.getenv(f"{nom.upper()}_MODEL") or modele, reglages))
        if not self.clients:
            raise IAIndisponible("Aucune clé API trouvée. Renseigner GROQ_API_KEY dans le fichier .env.")

    def demander(self, consigne: str, donnees: str, schema: dict) -> dict:
        """Réponse conforme au schéma, ou IAIndisponible."""
        messages = [{"role": "system", "content": consigne}, {"role": "user", "content": donnees}]
        forme = {"type": "json_schema", "json_schema": {"name": "reponse", "strict": True, "schema": schema}}
        echecs = []
        for nom, client, modele, reglages in self.clients:
            for essai in range(1, ESSAIS + 1):
                try:
                    r = client.chat.completions.create(
                        model=modele, messages=messages, response_format=forme, temperature=0, **reglages)
                    reponse = json.loads(r.choices[0].message.content or "")
                    _verifier(reponse, schema)
                    return reponse
                except (openai.APIError, ValueError, IndexError) as e:
                    attente = _attente(e) if essai < ESSAIS else None
                    if attente is not None:
                        time.sleep(attente)
                        continue
                    echecs.append(f"{nom} : {_raison(e)}")
                    journal.warning("%s n'a pas répondu (%s)", nom, _raison(e))
                    break
        raise IAIndisponible("L'IA est indisponible. " + " ; ".join(echecs))


def _attente(e: Exception) -> float | None:
    """Secondes à patienter avant un nouvel essai, ou None s'il vaut mieux changer de fournisseur."""
    if isinstance(e, openai.InternalServerError):  # 5xx : service débordé, souvent pour quelques secondes
        return 8
    if not isinstance(e, openai.RateLimitError):
        return None
    try:
        secondes = float(e.response.headers.get("retry-after", ""))
    except ValueError:
        return None
    return secondes + 1 if secondes <= ATTENTE_MAX else None


def _verifier(valeur, schema: dict) -> None:
    """Le format est demandé au fournisseur, mais on vérifie : il peut ne pas le respecter."""
    genre = schema["type"]
    if genre == "object":
        if not isinstance(valeur, dict):
            raise ValueError("objet attendu")
        for champ, sous in schema["properties"].items():
            if champ not in valeur:
                raise ValueError(f"champ absent : {champ}")
            _verifier(valeur[champ], sous)
    elif genre == "array":
        if not isinstance(valeur, list):
            raise ValueError("liste attendue")
        for v in valeur:
            _verifier(v, schema["items"])
    elif type(valeur) is not {"string": str, "integer": int, "boolean": bool}[genre]:
        raise ValueError(f"{genre} attendu")


def _raison(e: Exception) -> str:
    # On n'affiche pas le message d'origine : il peut contenir un morceau de la clé.
    if isinstance(e, openai.RateLimitError):
        return "limite d'utilisation atteinte"
    if isinstance(e, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return "clé API refusée"
    if isinstance(e, openai.NotFoundError):
        return "modèle introuvable"
    if isinstance(e, openai.APITimeoutError):
        return "pas de réponse à temps"
    if isinstance(e, openai.APIConnectionError):
        return "connexion impossible"
    if isinstance(e, openai.APIStatusError):
        return f"erreur HTTP {e.status_code}"
    return "réponse inexploitable"
