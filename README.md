<img src="src/vigia/web/icone.svg" alt="" width="72">

# Vigia

[![tests](https://github.com/7Pacifique/vigia/actions/workflows/tests.yml/badge.svg)](https://github.com/7Pacifique/vigia/actions/workflows/tests.yml)

**Toute ta veille en une page, et l'essentiel sur Telegram à 8 h.**

Vigia lit 121 sources (blogs, presse, YouTube, offres, concours), regroupe les articles qui parlent du même sujet, les note selon ton profil et résume ceux qui comptent. Il signale aussi les dates limites avant qu'elles passent.

![La page du jour : les dates limites placées sur une carte, de la plus proche à la plus lointaine, puis l'essentiel du jour et ce qui explose partout](docs/interface.png)

## Ce que fait Vigia

- **L'essentiel du jour** : 8 sujets au plus, résumés, avec une ligne « Pour toi » écrite d'après ton profil.
- **Ça explose partout** : les sujets les plus repris, tous domaines confondus.
- **Les dates limites** des stages, bourses et concours, lues dans les annonces.
- **Un digest Telegram** chaque matin, et 3 alertes au plus par 24 heures : une date limite à 2 jours ou moins, un mot que tu suis, un sujet important repris par 4 sources.
- **Recherche, favoris et articles lus**, dans une page qui tourne sur ton ordinateur.

## Installation

Il faut Python 3.11 ou plus, et une clé [Groq](https://console.groq.com/keys) (gratuite) ou [Gemini](https://aistudio.google.com/apikey).

### Windows (PowerShell)

```powershell
git clone https://github.com/7Pacifique/vigia.git
cd vigia
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env                  # puis y renseigner au moins une clé
mkdir data
Copy-Item profil.exemple.md data\profil.md   # puis y décrire ce qui t'intéresse
Copy-Item mots.exemple.txt data\mots.txt     # les mots qui déclenchent une alerte
```

### Linux et macOS

```bash
git clone https://github.com/7Pacifique/vigia.git
cd vigia
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env                  # puis y renseigner au moins une clé
mkdir data
cp profil.exemple.md data/profil.md   # puis y décrire ce qui t'intéresse
cp mots.exemple.txt data/mots.txt     # les mots qui déclenchent une alerte
```

## Utilisation

```powershell
python -m vigia collecter    # lire les sources
python -m vigia trier        # noter les nouveautés
python -m vigia essentiel    # écrire l'essentiel du jour
python -m vigia app          # ouvrir Vigia dans sa propre fenêtre
```

Sous Windows, `python -m vigia raccourci` pose Vigia sur le bureau. La fenêtre utilise Edge ou Chrome, sans onglets ni barre d'adresse, et tout s'arrête quand on la ferme.

Pour Telegram, crée un bot en écrivant à [@BotFather](https://t.me/BotFather), mets sa clé dans `.env`, puis lance `python -m vigia telegram`. `digest` et `alertes` envoient les messages ; avec `--apercu`, ils les affichent sans rien envoyer.

### Choisir ses sources

Copie `sources.exemple.toml` sous le nom `data/sources.toml`, puis ajoute ou retire des blocs :

```toml
[[source]]
theme = "dev"
nom = "Mon blog préféré"
url = "https://exemple.com/feed"
```

`python -m vigia sources` vérifie que chacune répond.

## Automatiser avec GitHub Actions

Vigia peut tourner trois fois par jour sans ton ordinateur. Tes données restent dans un second dépôt, **privé** :

1. Crée un dépôt privé, par exemple `vigia-data`, et envoie-y le contenu du dossier `data/` (sans les fichiers `.db`).
2. Copie [automatisation/veille.yml](automatisation/veille.yml) dans son dossier `.github/workflows/`.
3. Ajoute les secrets `GROQ_API_KEY`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHAT_ID` dans **Settings → Secrets and variables → Actions**.
4. Lance une première tournée depuis l'onglet **Actions**.

À l'ouverture, puis toutes les 30 minutes, l'application récupère la dernière veille et envoie tes changements de profil, de mots ou de sources. Il faut pour cela que `data/` soit un clone de ce dépôt privé, et que Git soit installé.

La branche `veille` ne contient qu'un commit, remplacé à chaque tournée : versionner la base ferait vite grossir le dépôt.

## Comment ça marche

```text
121 sources → collecte → regroupement → tri par l'IA → résumés → Telegram
                              └────────── SQLite ──────────┘ → ta page
```

- Les doublons sont regroupés par la ressemblance de leurs textes (TF-IDF), sans IA.
- L'IA note des groupes d'articles en un seul appel, pour tenir dans les offres gratuites. Groq passe en premier, Gemini prend le relais.
- Si l'IA ne répond pas, la collecte est gardée et la tournée suivante rattrape le digest.

## Tes données

- Les titres, les extraits des articles et ton profil sont envoyés à Groq ou à Gemini. N'écris rien de sensible dans ton profil.
- Les favoris et les articles lus restent sur ton ordinateur.
- La page n'est accessible que depuis ton ordinateur.

## Limites

- Les résumés et les notes viennent d'une IA : ouvre la source avant de t'y fier, surtout pour une date limite.
- Deux sujets proches sont parfois regroupés à tort.
- GitHub peut démarrer une tournée en retard. Vigia part en avance pour viser 8 h, sans garantie.
- Facebook, Instagram, X et Reddit ne sont pas suivis.

## Tests

```powershell
pytest
```

Aucune clé n'est nécessaire : l'IA et Telegram sont remplacés par des faux.

## Licence

Code sous [MIT](LICENSE). Les polices National Park et Instrument Sans sont sous [licence OFL](src/vigia/web/polices).
