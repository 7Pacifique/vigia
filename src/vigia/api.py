"""Le dashboard : l'interface et son API, pour ce PC seulement. Lancement : python -m vigia dashboard"""

from __future__ import annotations

import asyncio
import datetime as dt
import mimetypes
import time
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .consultation import Consultation, VeilleAbsente
from .lecture import UTC

HOTES = ["127.0.0.1", "localhost"]
PAGE = Path(__file__).with_name("web")
POLITIQUE = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"

Theme = Literal["ia", "dev", "afrique", "opportunites", "business", "creation", "tendances"]
Debut = Annotated[int, Query(ge=0, le=1_000_000)]  # nombre de sujets déjà affichés

# Windows peut associer .js à « text/plain » : le navigateur refuserait le script.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("font/woff2", ".woff2")


class Etat(BaseModel):
    lu: bool | None = None
    favori: bool | None = None


class Presence:
    """Les pages ouvertes, pour savoir quand l'application peut s'arrêter."""

    def __init__(self):
        self.pages = 0
        self.derniere: float | None = None  # dernière fermeture d'une page


def maintenant() -> dt.datetime:
    return dt.datetime.now(UTC)


def creer_app(veille: str | Path = "data/vigia.db", perso: str | Path = "data/perso.db") -> FastAPI:
    app = FastAPI(title="Vigia")
    c = Consultation(veille, perso)
    presence = app.state.presence = Presence()

    @app.get("/api/accueil")
    def accueil(jour: str | None = None) -> dict:
        return c.accueil(maintenant(), jour)

    @app.get("/api/themes/{theme}")
    def theme(theme: Theme, type: str | None = None, non_lus: bool = False, debut: Debut = 0) -> dict:
        return c.theme(theme, maintenant(), type, non_lus, debut)

    @app.get("/api/echeances")
    def echeances() -> dict:
        return {"sujets": c.echeances(maintenant()), "suite": False}

    @app.get("/api/favoris")
    def favoris() -> dict:
        return {"sujets": c.favoris(), "suite": False}

    @app.get("/api/recherche")
    def recherche(q: Annotated[str, Query(max_length=200)], debut: Debut = 0) -> dict:
        return c.chercher(q, debut)

    @app.get("/api/presence")
    async def suivre() -> StreamingResponse:
        """Reste ouverte tant que la page l'est, et la prévient quand une nouvelle veille arrive."""
        def version() -> int:
            return c.veille.stat().st_mtime_ns if c.veille.exists() else 0

        async def flux():
            presence.pages += 1
            connue = version()
            try:
                yield "retry: 1000\n\n"
                while True:
                    await asyncio.sleep(1.5)
                    nouvelle = version()
                    yield "event: veille\ndata: nouvelle\n\n" if nouvelle != connue else ":\n\n"
                    connue = nouvelle
            finally:
                presence.pages -= 1
                presence.derniere = time.monotonic()

        return StreamingResponse(flux(), media_type="text/event-stream")

    @app.put("/api/sujets/{article}")
    def marquer(article: int, etat: Etat) -> dict:
        sujet = c.marquer(article, maintenant(), etat.lu, etat.favori)
        if sujet is None:
            raise HTTPException(404, "Ce sujet n'existe plus.")
        return sujet

    @app.exception_handler(VeilleAbsente)
    def veille_absente(_: Request, __: VeilleAbsente) -> JSONResponse:
        return JSONResponse({"detail": "Aucune collecte pour l'instant. Lancer : python -m vigia collecter"}, 503)

    @app.middleware("http")
    async def proteger(requete: Request, suite):
        # Un autre site ouvert dans le navigateur ne doit pas pouvoir agir ici.
        origine = requete.headers.get("origin")
        if origine and origine != f"{requete.url.scheme}://{requete.headers.get('host')}":
            return JSONResponse({"detail": "Requête refusée."}, 403)
        reponse = await suite(requete)
        if not requete.url.path.startswith(("/docs", "/openapi")):
            reponse.headers["Content-Security-Policy"] = POLITIQUE
        reponse.headers["Cache-Control"] = "no-cache"
        reponse.headers["Referrer-Policy"] = "no-referrer"
        return reponse

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOTES)
    app.mount("/", StaticFiles(directory=PAGE, html=True))
    return app
