"""Commandes : python -m vigia collecter | trier | essentiel | digest | alertes | tournee | app | raccourci | dashboard | telegram | sources."""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sqlite3
import sys
import time
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

from .base import enregistrer, ouvrir
from .collecte import Resultat, collecter
from .ia import IA, IAIndisponible
from .lecture import UTC
from .messages import PasEncorePret, alerter, chercher_alertes, digest, ecrire_digest, lire_mots
from .selection import essentiel, tendances
from .sources import ErreurSources, lire_reglages, lire_sources
from .synchro import ErreurSynchro, synchroniser
from .telegram import ErreurTelegram, Telegram
from .tournee import tournee
from .tri import trier

AIDE = """collecter : enregistrer les nouveautés
trier     : les faire noter par l'IA, selon profil.md
essentiel : écrire l'essentiel du jour et ce qui explose partout
digest    : envoyer l'essentiel du jour sur Telegram, une seule fois par jour
alertes   : envoyer ce qui ne peut pas attendre demain
tournee   : tout faire d'un coup, pour un lancement automatique
app       : ouvrir Vigia dans sa propre fenêtre
raccourci : mettre Vigia sur le bureau (Windows)
dashboard : ouvrir la veille dans le navigateur, sur ce PC
telegram  : vérifier le bot et trouver le numéro de conversation
sources   : vérifier les sources sans rien enregistrer"""


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m vigia", description="Une veille automatisée.\n\n" + AIDE,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("commande", choices=["collecter", "trier", "essentiel", "digest", "alertes", "tournee", "app", "raccourci", "dashboard", "telegram", "sources"])
    parser.add_argument("--base", default="data/vigia.db", help="fichier SQLite (défaut : %(default)s)")
    parser.add_argument("--sources", help="liste des sources (défaut : data/sources.toml, sinon sources.exemple.toml)")
    parser.add_argument("--profil", default="data/profil.md", help="qui vous êtes, pour l'IA (défaut : %(default)s)")
    parser.add_argument("--mots", default="data/mots.txt", help="mots suivis pour les alertes (défaut : %(default)s)")
    parser.add_argument("--apercu", action="store_true", help="digest et alertes : afficher sans envoyer")
    parser.add_argument("--heure", type=dt.time.fromisoformat, default=dt.time(8), help="tournee : heure du digest (défaut : 08:00)")
    parser.add_argument("--port", type=int, default=8010, help="port du dashboard (défaut : %(default)s)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    load_dotenv(find_dotenv(usecwd=True))

    if args.commande == "dashboard":
        import uvicorn

        from .api import creer_app

        print(f"Vigia : http://127.0.0.1:{args.port} (Ctrl+C pour arrêter)", flush=True)
        uvicorn.run(creer_app(args.base, Path(args.base).with_name("perso.db")), host="127.0.0.1", port=args.port, log_level="warning")
        return 0

    if args.commande in ("app", "raccourci"):
        return application(args)

    fichier = args.sources or ("data/sources.toml" if Path("data/sources.toml").exists() else "sources.exemple.toml")
    maintenant = dt.datetime.now(UTC)
    try:
        if args.commande in ("collecter", "sources"):
            return interroger(args, lire_sources(fichier), maintenant)
        if args.commande == "telegram":
            return regler_telegram(Telegram())
        if args.commande in ("digest", "alertes"):
            return ecrire(args, maintenant)
        profil = Path(args.profil).read_text(encoding="utf-8").strip()
        ia, con = IA(), ouvrir(args.base)
        try:
            if args.commande == "tournee":
                bien = tournee(con, lire_sources(fichier), lire_reglages(fichier), profil, lire_mots(args.mots), args.heure, ia, Telegram())
                return 0 if bien else 1
            if args.commande == "trier":
                print(f"{trier(con, ia, profil, maintenant, dire=print)} sujets notés")
            else:
                lire_sources(fichier)
                essentiel(con, ia, profil, maintenant)
                tendances(con, ia, maintenant, lire_reglages(fichier).get("sport_max_tendances", 1))
                montrer_selections(con, maintenant)
        finally:
            con.close()
        return 0
    except FileNotFoundError:
        print(f"Profil introuvable : {args.profil}. Copier profil.exemple.md et le remplir.", file=sys.stderr)
    except (ErreurSources, IAIndisponible, ErreurTelegram, PasEncorePret) as e:
        print(e, file=sys.stderr)
    return 1


def application(args) -> int:
    from . import bureau

    def recevoir() -> None:
        try:
            synchroniser(Path(args.base).parent)
        except ErreurSynchro as e:
            print(e, file=sys.stderr)  # hors ligne par exemple : la veille déjà reçue suffit

    try:
        if args.commande == "raccourci":
            print(f"Raccourci créé : {bureau.creer_raccourci()}")
        else:
            bureau.lancer(Path(args.base), Path(args.base).with_name("perso.db"), args.port, recevoir)
        return 0
    except OSError as e:
        bureau.prevenir(str(e))
        return 1


def ecrire(args, maintenant: dt.datetime) -> int:
    """Le digest ou les alertes, envoyés ou seulement affichés."""
    con, mots = ouvrir(args.base), lire_mots(args.mots)
    try:
        if args.apercu:
            textes = ecrire_digest(con, maintenant) if args.commande == "digest" else [t for _, t in chercher_alertes(con, mots, maintenant)]
            print("\n\n---\n\n".join(textes) or "rien à envoyer")
        elif args.commande == "digest":
            print(f"{digest(con, maintenant, Telegram().envoyer)} message(s) envoyé(s)")
        else:
            print(f"{alerter(con, mots, maintenant, Telegram().envoyer)} alerte(s) envoyée(s)")
    finally:
        con.close()
    return 0


def regler_telegram(telegram: Telegram) -> int:
    print(f"Bot trouvé : @{telegram.nom()}")
    if telegram.destinataire:
        telegram.envoyer("Vigia est bien relié à cette conversation.")
        print("Message d'essai envoyé.")
        return 0
    conversations = telegram.conversations()
    if not conversations:
        print("Aucune conversation : envoyer /start au bot dans Telegram, puis relancer cette commande.")
        return 1
    print("Copier dans .env la ligne qui porte votre nom :")
    for numero, nom in conversations.items():
        print(f"  TELEGRAM_CHAT_ID={numero}    ({nom})")
    return 0


def interroger(args, sources, maintenant: dt.datetime) -> int:
    debut = time.monotonic()
    print(f"Lecture de {len(sources)} sources…", flush=True)
    resultats = collecter(sources, maintenant)
    if args.commande == "sources":
        for r in resultats:
            print(f"{'ECHEC' if r.erreur else 'ok':6}{r.source.theme:13}{r.source.nom:40}{r.erreur or len(r.articles)}")
    else:
        montrer_collecte(args.base, resultats, maintenant)
    pannes = [r for r in resultats if r.erreur]
    print(f"\n{len(resultats) - len(pannes)}/{len(resultats)} sources lues en {time.monotonic() - debut:.0f} s")
    for r in pannes:
        print(f"  en panne : {r.source.nom} ({r.erreur})")
    # Quelques pannes sont normales ; plus de la moitié, c'est un vrai problème.
    return 1 if len(pannes) * 2 > len(resultats) else 0


def montrer_collecte(base: str, resultats: list[Resultat], maintenant: dt.datetime) -> None:
    con = ouvrir(base)
    try:
        nouveautes = enregistrer(con, resultats, maintenant)
    finally:
        con.close()
    par_theme: dict[str, int] = {}
    for r in resultats:
        par_theme[r.source.theme] = par_theme.get(r.source.theme, 0) + nouveautes[r.source.nom]
    print(f"{sum(nouveautes.values())} nouveautés")
    for theme, n in par_theme.items():
        print(f"  {theme:13}{n:5}")


def montrer_selections(con: sqlite3.Connection, maintenant: dt.datetime) -> None:
    for rubrique, titre in (("essentiel", "L'ESSENTIEL DU JOUR"), ("tendances", "ÇA EXPLOSE PARTOUT")):
        print(f"\n{titre}")
        lignes = con.execute(
            "SELECT s.*, a.source, a.url FROM selections s JOIN articles a ON a.id = s.article"
            " WHERE jour = ? AND rubrique = ? ORDER BY rang", (maintenant.date().isoformat(), rubrique)).fetchall()
        for x in lignes:
            print(f"\n{x['rang']}. {x['titre']}\n   {x['resume']}\n   → {x['pourquoi']}\n   {x['source']} : {x['url']}")
        if not lignes:
            print("  rien à signaler")


if __name__ == "__main__":
    sys.exit(main())
