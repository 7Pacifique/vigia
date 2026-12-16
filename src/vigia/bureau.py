"""Vigia comme une application : sa propre fenêtre, et un raccourci sur le bureau.

La fenêtre est Edge (ou Chrome) en mode application, sans onglets ni barre d'adresse.
Le serveur s'arrête quand plus aucune page de Vigia n'est ouverte : chaque page garde
une connexion ouverte (/api/presence). On ne peut pas surveiller le navigateur lui-même,
car il confie souvent la fenêtre à un processus déjà lancé.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path

import uvicorn

from .api import creer_app

FENETRE = "1240,860"
SANS_PAGE = 6  # secondes : recharger la page prend bien moins
PREMIERE_PAGE = 90  # la fenêtre ne s'est jamais ouverte
ENTRE_DEUX_SYNCHROS = 30 * 60

RACCOURCI = r"""
$ErrorActionPreference = 'Stop'
$chemin = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Vigia.lnk'
$lien = (New-Object -ComObject WScript.Shell).CreateShortcut($chemin)
$lien.TargetPath = $env:VIGIA_PYTHON
$lien.Arguments = '-m vigia app'
$lien.WorkingDirectory = $env:VIGIA_DOSSIER
$lien.IconLocation = "$($env:VIGIA_ICONE),0"
$lien.Description = 'Vigia, ta veille du jour'
$lien.Save()
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Write-Output $chemin
"""


def navigateur() -> str | None:
    """Edge d'abord, puis Chrome : les deux savent ouvrir une fenêtre d'application."""
    if sys.platform == "win32":
        dossiers = [os.environ[v] for v in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData") if os.environ.get(v)]
        chemins = [Path(d, suite) for suite in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe") for d in dossiers]
    elif sys.platform == "darwin":
        chemins = [Path(f"/Applications/{n}.app/Contents/MacOS/{n}") for n in ("Microsoft Edge", "Google Chrome")]
    else:
        chemins = []
    trouves = [str(c) for c in chemins if c.is_file()] + [c for n in ("microsoft-edge", "google-chrome", "chromium") if (c := shutil.which(n))]
    return trouves[0] if trouves else None


def ouvrir_fenetre(url: str) -> None:
    if programme := navigateur():
        # Le profil habituel du navigateur : les articles s'ouvrent dans des onglets où l'on est déjà connecté.
        subprocess.Popen([programme, f"--app={url}", f"--window-size={FENETRE}"])
    else:
        webbrowser.open(url)


def deja_lance(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/openapi.json", timeout=1) as r:
            return json.load(r).get("info", {}).get("title") == "Vigia"
    except (OSError, ValueError, AttributeError):
        return False


def libre(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def choisir_port(port: int, patience: float = 8) -> int | None:
    """Le port à utiliser, ou None si Vigia y tourne déjà."""
    fin = time.monotonic() + patience
    while not libre(port):
        if deja_lance(port):
            return None
        if time.monotonic() > fin:  # un autre programme l'occupe
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                return s.getsockname()[1]
        time.sleep(0.2)  # un double-clic impatient : l'autre Vigia est peut-être en train de démarrer
    return port


def lancer(veille: Path, perso: Path, port: int, synchroniser: Callable[[], object], ouvrir: Callable[[str], None] = ouvrir_fenetre) -> None:
    """Ouvre Vigia et rend la main une fois toutes ses fenêtres fermées."""
    if (choisi := choisir_port(port)) is None:
        ouvrir(f"http://127.0.0.1:{port}/")
        return
    port = choisi
    app = creer_app(veille, perso)
    # log_config=None : sans console (pythonw), uvicorn ne trouve pas où écrire et s'arrêterait.
    serveur = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, timeout_graceful_shutdown=1))
    fil = threading.Thread(target=serveur.run, daemon=True)
    fil.start()
    while not serveur.started:
        if not fil.is_alive():
            if deja_lance(port):  # deux lancements au même instant : l'autre a gagné
                ouvrir(f"http://127.0.0.1:{port}/")
                return
            raise OSError("Le serveur de Vigia n'a pas démarré.")
        time.sleep(0.05)
    fini = threading.Event()
    threading.Thread(target=_synchroniser_souvent, args=(synchroniser, fini), daemon=True).start()
    ouvrir(f"http://127.0.0.1:{port}/")
    try:
        attendre_la_fermeture(app.state.presence)
    except KeyboardInterrupt:
        pass
    finally:
        fini.set()
        serveur.should_exit = True
        fil.join(5)


def attendre_la_fermeture(presence, pas: float = 0.5) -> None:
    debut = time.monotonic()
    while True:
        time.sleep(pas)
        if presence.pages:
            continue
        if presence.derniere is None:
            if time.monotonic() - debut > PREMIERE_PAGE:
                return
        elif time.monotonic() - presence.derniere > SANS_PAGE:
            return


def _synchroniser_souvent(synchroniser: Callable[[], object], fini: threading.Event) -> None:
    while True:
        synchroniser()
        if fini.wait(ENTRE_DEUX_SYNCHROS):
            return


def creer_raccourci() -> str:
    if sys.platform != "win32":
        raise OSError("Le raccourci n'est prévu que pour Windows. Lancer : python -m vigia app")
    python = Path(sys.executable).with_name("pythonw.exe")  # sans fenêtre noire
    env = {**os.environ, "VIGIA_PYTHON": str(python if python.is_file() else sys.executable), "VIGIA_DOSSIER": str(Path.cwd()),
           "VIGIA_ICONE": str(Path(__file__).with_name("web") / "icone.ico")}
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", RACCOURCI], env=env, capture_output=True, encoding="utf-8")
    if r.returncode:
        raise OSError("Windows a refusé de créer le raccourci.")
    return r.stdout.strip()


def prevenir(message: str) -> None:
    """Sans console, une erreur doit s'afficher quelque part."""
    if sys.platform == "win32" and sys.stderr is None:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message, "Vigia", 0x10)
    else:
        print(message, file=sys.stderr)
