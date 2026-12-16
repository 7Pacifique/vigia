"""Envoyer un message avec un bot Telegram.

L'adresse de l'API contient la clé du bot : aucune erreur de ce module ne reprend
le texte d'origine de requests, qui l'afficherait.
"""

from __future__ import annotations

import os
import time

import requests

TAILLE_MAX = 4000  # Telegram refuse au-delà de 4096 caractères
ATTENTE_MAX = 60


class ErreurTelegram(Exception):
    """Le message n'est pas parti."""


EXPLICATIONS = {
    401: "clé du bot refusée, vérifier TELEGRAM_BOT_TOKEN",
    403: "le bot est bloqué, ou la conversation n'est pas commencée : lui envoyer /start",
    404: "clé du bot refusée, vérifier TELEGRAM_BOT_TOKEN",
}


class Telegram:
    def __init__(self, cle: str | None = None, destinataire: str | None = None):
        self.cle = (cle or os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
        self.destinataire = (destinataire or os.getenv("TELEGRAM_CHAT_ID", "")).strip()
        if not self.cle:
            raise ErreurTelegram("TELEGRAM_BOT_TOKEN manque dans .env.")

    def envoyer(self, texte: str) -> None:
        if not self.destinataire:
            raise ErreurTelegram("TELEGRAM_CHAT_ID manque dans .env. Le trouver : python -m vigia telegram")
        self._appeler("sendMessage", chat_id=self.destinataire, text=texte, parse_mode="HTML", link_preview_options={"is_disabled": True})

    def nom(self) -> str:
        return self._appeler("getMe")["username"]

    def conversations(self) -> dict[int, str]:
        """Les personnes qui ont écrit au bot depuis 24 h : numéro de conversation et nom."""
        trouvees = {}
        for x in self._appeler("getUpdates"):
            chat = x.get("message", {}).get("chat", {})
            if chat.get("type") == "private":
                trouvees[chat["id"]] = " ".join(filter(None, (chat.get("first_name"), chat.get("last_name"))))
        return trouvees

    def _appeler(self, methode: str, **donnees):
        for essai in range(3):
            try:
                r = requests.post(f"https://api.telegram.org/bot{self.cle}/{methode}", json=donnees, timeout=30)
                corps = r.json()
            except (requests.RequestException, ValueError):
                # La demande a pu aboutir malgré tout : la refaire risquerait d'envoyer deux fois le message.
                raise ErreurTelegram("Telegram ne répond pas.") from None
            if corps.get("ok"):
                return corps["result"]
            attente = corps.get("parameters", {}).get("retry_after", 0)
            if r.status_code != 429 or attente > ATTENTE_MAX or essai == 2:
                break
            time.sleep(attente + 1)
        raison = EXPLICATIONS.get(r.status_code) or str(corps.get("description", f"erreur {r.status_code}"))
        raise ErreurTelegram(f"Message refusé par Telegram : {raison.replace(self.cle, '***')}.")
