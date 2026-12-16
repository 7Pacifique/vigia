"""Une tournée complète, lancée plusieurs fois par jour par GitHub Actions.

Chaque étape peut échouer sans annuler les autres : une IA indisponible n'empêche pas
d'enregistrer la collecte. Le digest part à la première tournée qui réussit à l'écrire.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import time
from collections.abc import Callable

from .base import enregistrer, purger
from .collecte import collecter
from .ia import IA, IAIndisponible
from .lecture import UTC
from .messages import alerter, digest, digest_parti
from .selection import essentiel, tendances
from .sources import Source
from .telegram import ErreurTelegram, Telegram
from .tri import trier

ATTENTE_MAX = 60 * 60  # secondes avant l'heure du digest


def tournee(con: sqlite3.Connection, sources: list[Source], reglages: dict, profil: str, mots: list[str], heure: dt.time,
            ia: IA, telegram: Telegram, horloge: Callable[[], dt.datetime] = lambda: dt.datetime.now(UTC), dire=print) -> bool:
    """Vrai si tout s'est bien passé."""
    maintenant, bien = horloge(), True

    def essayer(quoi: str, action: Callable[[], object]) -> bool:
        nonlocal bien
        try:
            dire(f"{quoi} : {action()}")
            return True
        except (IAIndisponible, ErreurTelegram) as e:
            dire(f"{quoi} : échec. {e}")
            bien = False
            return False

    resultats = collecter(sources, maintenant)
    pannes = [r.source.nom for r in resultats if r.erreur]
    dire(f"Collecte : {sum(enregistrer(con, resultats, maintenant).values())} nouveautés, {len(pannes)} sources en panne {pannes or ''}")
    bien = len(pannes) * 2 <= len(resultats)
    essayer("Tri", lambda: trier(con, ia, profil, maintenant))

    if avance(heure, maintenant) > ATTENTE_MAX:
        dire("Digest : trop tôt, il partira à la prochaine tournée")
    elif not digest_parti(con, maintenant):
        if not con.execute("SELECT 1 FROM selections WHERE jour = ? AND rubrique = 'essentiel'", (maintenant.date().isoformat(),)).fetchone():
            essayer("Essentiel", lambda: essentiel(con, ia, profil, maintenant))
            essayer("Tendances", lambda: tendances(con, ia, maintenant, reglages.get("sport_max_tendances", 1)))
        if con.execute("SELECT 1 FROM selections WHERE jour = ? AND rubrique = 'essentiel'", (maintenant.date().isoformat(),)).fetchone():
            attendre(heure, horloge)
            essayer("Digest", lambda: digest(con, maintenant, telegram.envoyer))
    essayer("Alertes", lambda: alerter(con, mots, horloge(), telegram.envoyer))
    purger(con, maintenant)
    return bien


def avance(heure: dt.time, maintenant: dt.datetime) -> float:
    """Secondes qui restent avant cette heure, aujourd'hui ; négatif si elle est passée."""
    ici = maintenant.astimezone()
    return (ici.replace(hour=heure.hour, minute=heure.minute, second=0, microsecond=0) - ici).total_seconds()


def attendre(heure: dt.time, horloge: Callable[[], dt.datetime], dormir=time.sleep) -> None:
    """GitHub démarre souvent en retard : on part en avance, puis on attend l'heure juste."""
    reste = avance(heure, horloge())
    if 0 < reste <= ATTENTE_MAX:
        dormir(reste)
