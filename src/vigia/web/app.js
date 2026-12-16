const THEMES = {
  ia: "IA et outils", creation: "Création et réseaux sociaux", opportunites: "Opportunités", dev: "Développement",
  afrique: "Afrique et Bénin", business: "Business et argent", tendances: "Actualité",
};
const TYPES = { mission: "Missions", emploi: "Emplois", stage: "Stages", bourse: "Bourses", concours: "Concours", formation: "Formations" };
const HORIZON = 30; // jours visibles sur la carte
const PROCHE = 7;

const $ = (s) => document.querySelector(s);
const contenu = $("#contenu"), champ = $("#recherche input");

/** Crée un élément. Les textes passent toujours par des nœuds texte, jamais par du HTML. */
function el(nom, attributs = {}, ...enfants) {
  const e = document.createElement(nom);
  for (const [cle, v] of Object.entries(attributs)) {
    if (cle.startsWith("on")) e.addEventListener(cle.slice(2), v);
    else if (v === true) e.setAttribute(cle, "");
    else if (v != null && v !== false) e.setAttribute(cle, v);
  }
  e.append(...enfants.flat().filter((x) => x != null && x !== false && x !== "").map((x) => (typeof x === "string" ? insecable(x) : x)));
  return e;
}
/** « : », « ? » et les guillemets ne doivent pas se retrouver seuls en début ou en fin de ligne. */
const insecable = (t) => t.replace(/ ([:;!?»])/g, "\u00a0$1").replace(/« /g, "«\u00a0");
function svg(nom, attributs = {}, ...enfants) {
  const e = document.createElementNS("http://www.w3.org/2000/svg", nom);
  for (const [cle, v] of Object.entries(attributs)) e.setAttribute(cle, v);
  e.append(...enfants);
  return e;
}
const icone = (id) => svg("svg", { class: "icone", "aria-hidden": "true" }, svg("use", { href: `#i-${id}` }));

// --- Serveur ---

async function demander(chemin, options) {
  let r;
  try {
    r = await fetch(`/api/${chemin}`, options);
  } catch {
    throw new Error("Vigia ne répond plus. Relancer : python -m vigia dashboard");
  }
  const corps = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof corps.detail === "string" ? corps.detail : "Cette demande n'a pas abouti.");
  return corps;
}

let effacer;
function annoncer(texte) {
  $("#annonce").textContent = texte;
  clearTimeout(effacer);
  effacer = setTimeout(() => ($("#annonce").textContent = ""), 5000);
}

// --- Dates ---

const jourLocal = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
const dateDe = (jour) => new Date(`${jour}T12:00:00`);
const enClair = (jour, options = { weekday: "long", day: "numeric", month: "long" }) => dateDe(jour).toLocaleDateString("fr-FR", options);
const jourEtMois = (jour) => enClair(jour, { day: "numeric", month: "long" });
const reste = (jour) => Math.round((dateDe(jour) - dateDe(jourLocal(new Date()))) / 864e5);
const majuscule = (t) => t[0].toUpperCase() + t.slice(1);

function quand(jour) {
  const n = reste(jour);
  return n <= 0 ? "aujourd'hui" : n === 1 ? "demain" : `dans ${n} jours`;
}
function nomDuJour(jour) {
  const n = -reste(jour);
  return n === 0 ? "Aujourd'hui" : n === 1 ? "Hier" : majuscule(enClair(jour));
}
function ilYA(moment) {
  const minutes = Math.round((Date.now() - new Date(moment)) / 6e4);
  if (minutes < 2) return "à l'instant";
  if (minutes < 60) return `il y a ${minutes} minutes`;
  const heures = Math.round(minutes / 60);
  return heures < 48 ? `il y a ${heures} heure${heures > 1 ? "s" : ""}` : `il y a ${Math.round(heures / 24)} jours`;
}

// --- Un sujet ---

/** Change l'état à l'écran tout de suite, et le rétablit si l'enregistrement échoue. */
async function marquer(sujet, changement) {
  const avant = { lu: sujet.lu, favori: sujet.favori };
  const appliquer = (etat) => {
    Object.assign(sujet, etat);
    for (const e of document.querySelectorAll(`[data-groupe="${sujet.groupe}"]`)) {
      e.classList.toggle("lu", sujet.lu);
      for (const b of e.querySelectorAll("[data-etat]")) b.setAttribute("aria-pressed", sujet[b.dataset.etat]);
    }
  };
  appliquer(changement);
  try {
    await demander(`sujets/${sujet.id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changement) });
  } catch (e) {
    appliquer(avant);
    annoncer(e.message);
  }
}

function lien(url, texte, sujet) {
  if (!url) return el("span", {}, texte);
  const ouvrir = () => !sujet.lu && marquer(sujet, { lu: true });
  return el("a", { href: url, target: "_blank", rel: "noopener noreferrer", onclick: ouvrir, onauxclick: (e) => e.button === 1 && ouvrir() }, texte);
}

function actions(sujet) {
  const bouton = (etat, libelle) => el("button", {
    type: "button", class: `action ${etat}`, "data-etat": etat, "aria-pressed": String(sujet[etat]), title: libelle,
    "aria-label": `${libelle} : ${sujet.titre}`, onclick: () => marquer(sujet, { [etat]: !sujet[etat] }),
  }, icone(etat));
  return el("div", { class: "actions" }, bouton("favori", "Favori"), bouton("lu", "Lu"));
}

const nomSujet = (sujet) => el("h3", { class: "nom" }, lien(sujet.url, sujet.titre, sujet));
const conteneur = (sujet, classe = "") => ({ class: `${classe}${sujet.lu ? " lu" : ""}`, "data-groupe": sujet.groupe });
const classeQuand = (sujet) => {
  const n = reste(sujet.date_limite);
  return `quand${n >= 0 && n <= PROCHE ? " proche" : ""}`;
};

function infos(sujet, avecTheme) {
  return el("p", { class: "infos" },
    sujet.date_limite && el("span", { class: classeQuand(sujet) }, reste(sujet.date_limite) < 0
      ? `Terminé depuis le ${jourEtMois(sujet.date_limite)}` : `Avant le ${jourEtMois(sujet.date_limite)}, ${quand(sujet.date_limite)}`),
    TYPES[sujet.type] && el("span", {}, majuscule(sujet.type)),
    avecTheme && el("span", {}, THEMES[sujet.theme]),
    lien(sujet.url, sujet.source, sujet),
    sujet.autres.map((a) => lien(a.url, a.source, sujet)));
}

function ligne(sujet, avecTheme = false) {
  return el("li", conteneur(sujet, "sujet"), nomSujet(sujet), actions(sujet),
    sujet.resume ? el("p", { class: "texte" }, sujet.resume) : sujet.extrait && el("p", { class: "extrait" }, sujet.extrait),
    infos(sujet, avecTheme));
}

// --- L'horizon ---

/** Racine carrée : les jours proches ont plus de place que les lointains. */
const distance = (jours) => Math.sqrt(Math.min(Math.max(jours, 0), HORIZON) / HORIZON);

function horizon(echeances) {
  const visibles = echeances.filter((s) => reste(s.date_limite) <= HORIZON);
  const parJour = new Map();
  for (const s of visibles) parJour.set(s.date_limite, [...(parJour.get(s.date_limite) ?? []), s]);

  const approche = el("ul", { class: "approche cadre", "aria-live": "polite" });
  const montrer = (sujets) => approche.replaceChildren(...sujets.map((s) => el("li", conteneur(s),
    el("p", { class: classeQuand(s) }, `${jourEtMois(s.date_limite)}, ${quand(s.date_limite)}`), actions(s), nomSujet(s))));

  const large = el("div", { class: "large" });
  for (const jours of [7, 14]) {
    const e = el("span", { class: "sonde", "aria-hidden": "true" }, `${jours} j`);
    e.style.left = `${distance(jours) * 100}%`;
    large.append(e);
  }
  const feux = [...parJour].map(([jour, sujets]) => {
    const n = reste(jour), s = sujets.length > 1 ? "s" : "";
    const b = el("button", {
      type: "button", class: `feu${n <= PROCHE ? " proche" : ""}`, "aria-pressed": "false",
      "aria-label": `${majuscule(enClair(jour))}, ${quand(jour)} : ${sujets.length} date${s} limite${s}`,
      onclick: () => {
        const deja = b.getAttribute("aria-pressed") === "true";
        for (const f of feux) f.setAttribute("aria-pressed", String(f === b && !deja));
        montrer(deja ? visibles.slice(0, 3) : sujets);
      },
    }, svg("svg", { viewBox: "0 0 32 32", "aria-hidden": "true" }, svg("use", { href: "#i-feu" })), n <= 0 ? "J" : `J-${n}`);
    b.style.left = `${distance(n) * 100}%`;
    return b;
  });
  large.append(...feux);
  montrer(visibles.slice(0, 3));

  return el("section", { "aria-labelledby": "t-horizon" },
    el("div", { class: "horizon" }, carte(large, feux), el("h2", { id: "t-horizon", class: "cote-nom" }, "Dates limites"), large),
    approche,
    el("p", { class: "cadre suite-dates" }, visibles.length ? "" : "Aucune date limite dans les 30 prochains jours. ",
      echeances.length > 3 && el("a", { href: "#/dates" }, `Voir les ${echeances.length} dates limites`)));
}

/** Répartit les feux sur assez de rangs pour qu'aucun n'en recouvre un autre. */
function ranger(feux, boite) {
  const finDuRang = [0, 0, 0];
  let precedent = -1;
  const rangs = feux.map((f) => {
    const debut = f.offsetLeft;
    // On tourne entre les rangs libres, pour ne pas aligner des dates voisines.
    let rang = finDuRang.findIndex((_, i) => finDuRang[(precedent + 1 + i) % finDuRang.length] <= debut);
    rang = rang < 0 ? finDuRang.push(0) - 1 : (precedent + 1 + rang) % finDuRang.length;
    finDuRang[rang] = debut + f.offsetWidth + 4;
    return (precedent = rang);
  });
  const pas = Math.max(44, 160 / finDuRang.length);
  boite.style.height = `${pas * finDuRang.length + 50}px`;
  feux.forEach((f, i) => (f.style.top = `${10 + pas * (rangs[i] + .5)}px`));
}

/** Le fond de carte : la côte est aujourd'hui, chaque ligne de profondeur est un nombre de jours. */
function carte(large, feux) {
  const fond = svg("svg", { "aria-hidden": "true" });
  new ResizeObserver(() => {
    ranger(feux, fond.parentElement);
    const boite = fond.getBoundingClientRect(), zone = large.getBoundingClientRect(), h = boite.height;
    if (!h) return;
    const x = (jours) => zone.left - boite.left + distance(jours) * zone.width;
    const ligne = (c, a) => `${c + a} 0C${c - a} ${h * .2} ${c + a * 1.4} ${h * .38} ${c - a * .3} ${h * .55}S${c + a} ${h * .85} ${c - a * .6} ${h}`;
    const aplat = (classe, c, a) => svg("path", { class: classe, d: `M0 0L${ligne(c, a)}H0Z` });
    const trait = (classe, c, a) => svg("path", { class: classe, d: `M${ligne(c, a)}`, fill: "none" });
    const cote = x(0) - 22;
    fond.replaceChildren(
      aplat("fond-3", boite.width, 0),
      aplat("fond-2", x(14), 14), trait("contour", x(14), 14),
      aplat("fond-1", x(7), 12), trait("contour", x(7), 12),
      svg("path", { class: "terre", d: `M-4 0L${ligne(cote, 9)}H-4Z` }));
  }).observe(fond);
  return fond;
}

// --- Pages ---

const titrePage = (titre, sous, ...plus) => el("div", { class: "titre-page cadre" },
  el("div", {}, el("h1", { tabindex: "-1" }, titre), sous && el("p", {}, sous)), ...plus);

async function pageAccueil(jour) {
  const a = await demander(`accueil${jour ? `?${new URLSearchParams({ jour })}` : ""}`);
  if (!a.jour) {
    return [titrePage("Rien à lire pour l'instant"), horizon(a.echeances), el("p", { class: "cadre vide" },
      "L'essentiel du jour n'est pas encore écrit. Lancer : ", el("code", {}, "python -m vigia essentiel"))];
  }
  const i = a.jours.indexOf(a.jour), recent = i === 0;
  const aller = (libelle, dessin, cible) => el("button", {
    type: "button", class: "rond", "aria-label": libelle, title: libelle, disabled: !cible,
    onclick: () => (location.hash = cible === a.jours[0] ? "#/" : `#/jour/${cible}`),
  }, icone(dessin));
  return [
    titrePage(majuscule(enClair(a.jour)), recent && a.collecte_le && `Dernière collecte ${ilYA(a.collecte_le)}`,
      a.jours.length > 1 && el("div", { class: "jours" }, aller("Jour précédent", "avant", a.jours[i + 1]), aller("Jour suivant", "apres", a.jours[i - 1]))),
    recent && horizon(a.echeances),
    el("div", { class: "deux cadre" },
      el("section", { class: "essentiel" }, el("h2", {}, "L'essentiel du jour"),
        a.essentiel.length
          ? el("ol", {}, a.essentiel.map((s) => el("li", conteneur(s, "sujet"), nomSujet(s), actions(s), el("p", { class: "texte" }, s.resume),
            s.pourquoi && el("p", { class: "pour-toi" }, el("b", {}, "Pour toi : "), s.pourquoi), infos(s, true))))
          : el("p", { class: "vide" }, "Aucun sujet assez important ce jour-là.")),
      el("section", { class: "tendances" }, el("h2", {}, "Ça explose partout"),
        a.tendances.length
          ? el("ol", {}, a.tendances.map((s) => el("li", conteneur(s), nomSujet(s), el("p", { class: "texte" }, s.resume), el("p", { class: "infos" }, s.pourquoi))))
          : el("p", { class: "vide" }, "Aucune tendance nette ce jour-là."))),
    recent && el("div", { class: "blocs" }, el("div", { class: "cadre" }, Object.entries(a.themes).filter(([, s]) => s.length).map(([t, sujets]) =>
      el("section", {}, el("h2", {}, el("a", { href: `#/theme/${t}` }, THEMES[t])),
        el("ul", {}, sujets.map((s) => el("li", conteneur(s), nomSujet(s), el("p", { class: "infos" }, s.source)))),
        el("a", { class: "tout", href: `#/theme/${t}` }, "Tout voir", el("span", { class: "invisible" }, ` : ${THEMES[t]}`)))))),
    recent && a.en_panne.length > 0 && el("p", { class: "cadre pied" }, `Sources en panne depuis au moins 3 collectes : ${a.en_panne.join(", ")}.`),
  ];
}

/** Une liste qu'on allonge à la demande. `charger(debut)` renvoie { sujets, suite }. */
function liste(charger, { parJour = false, avecTheme = false, sansLus = () => false, vide }) {
  const zone = el("div", { class: "liste cadre" });
  const bouton = el("button", { type: "button", class: "bouton", onclick: () => suite() }, "Afficher la suite");
  let affiches = [], dernier = null, ul = null, tour = 0;
  async function suite() {
    const moi = tour;
    bouton.disabled = true;
    try {
      // Quand les lus sont masqués, le serveur ne compte plus ceux qu'on vient de lire.
      const r = await charger(affiches.filter((s) => !(sansLus() && s.lu)).length);
      if (moi !== tour) return;
      for (const s of r.sujets) {
        const jour = jourLocal(new Date(s.genre !== "annonce" && s.publie_le && s.publie_le < s.vu_le ? s.publie_le : s.vu_le));
        if (!ul || (parJour && jour !== dernier)) {
          ul = el("ul");
          if (parJour) bouton.before(el("h2", {}, nomDuJour(jour)));
          bouton.before(ul);
          dernier = jour;
        }
        ul.append(ligne(s, avecTheme));
      }
      affiches.push(...r.sujets);
      bouton.hidden = !r.suite;
      if (!affiches.length) bouton.before(el("p", { class: "vide" }, vide));
    } catch (e) {
      if (moi !== tour) return;
      if (affiches.length) annoncer(e.message);
      else zone.prepend(el("p", { class: "vide" }, e.message));
    } finally {
      if (moi === tour) bouton.disabled = false;
    }
  }
  zone.recommencer = () => {
    tour++;
    affiches = []; dernier = null; ul = null;
    bouton.hidden = true;
    zone.replaceChildren(bouton);
    return suite();
  };
  return zone;
}

async function pageTheme(theme) {
  let type = "", nonLus = false;
  const opportunites = theme === "opportunites";
  const zone = liste((debut) => demander(`themes/${theme}?${new URLSearchParams({ debut, non_lus: nonLus, ...(type && { type }) })}`), {
    parJour: !opportunites, sansLus: () => nonLus,
    vide: "Rien à afficher ici sur les 30 derniers jours. La recherche couvre toutes les archives.",
  });
  const choisir = (cle) => (e) => {
    type = cle;
    for (const b of e.currentTarget.parentElement.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
    zone.recommencer();
  };
  await zone.recommencer();
  return [
    titrePage(THEMES[theme], opportunites && "Les plus utiles pour toi d'abord, en variant les types",
      el("label", { class: "case" }, el("input", { type: "checkbox", onchange: (e) => { nonLus = e.target.checked; zone.recommencer(); } }), "Masquer les lus")),
    opportunites && el("div", { class: "cadre filtres", role: "group", "aria-label": "Type d'opportunité" },
      [["", "Toutes"], ...Object.entries(TYPES)].map(([cle, nom]) => el("button", { type: "button", class: "filtre", "aria-pressed": String(!cle), onclick: choisir(cle) }, nom))),
    zone];
}

async function pageListe(titre, sous, chemin, options) {
  const zone = liste((debut) => demander(`${chemin}${chemin.includes("?") ? "&" : "?"}debut=${debut}`), options);
  await zone.recommencer();
  return [titrePage(titre, sous), zone];
}

const PAGES = {
  "": () => pageAccueil(),
  jour: (jour) => pageAccueil(jour),
  theme: (theme) => (THEMES[theme] ? pageTheme(theme) : pageAccueil()),
  dates: () => pageListe("Dates limites", "Les annonces qui te correspondent, et tous tes favoris", "echeances", { vide: "Aucune date limite à venir." }),
  favoris: () => pageListe("Favoris", null, "favoris", { avecTheme: true, vide: "Aucun favori. L'étoile à côté d'un sujet le garde ici." }),
  recherche: (q) => pageListe(`« ${q} »`, "Dans toutes les archives, du plus récent au plus ancien", `recherche?q=${encodeURIComponent(q)}`,
    { avecTheme: true, vide: "Aucun résultat. Essayer un seul mot, ou le nom d'un média." }),
};

let visite = 0;
async function afficher() {
  const moi = ++visite;
  const [, page = "", ...fin] = location.hash.split("/");
  let parametre = fin.join("/");
  try { parametre = decodeURIComponent(parametre); } catch { /* adresse mal formée : gardée telle quelle */ }
  for (const a of document.querySelectorAll("header nav a")) {
    const ici = a.getAttribute("href") === (location.hash || "#/");
    if (ici) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    if (ici && a.closest("#themes")) a.scrollIntoView({ block: "nearest", inline: "center" });
  }
  if (document.activeElement !== champ) champ.value = page === "recherche" ? parametre : "";
  let morceaux;
  try {
    morceaux = await (PAGES[page] ?? PAGES[""])(parametre);
  } catch (e) {
    morceaux = [titrePage("La veille n'est pas disponible"), el("p", { class: "cadre vide" }, e.message)];
  }
  if (moi !== visite) return; // une autre page a été demandée entre-temps
  contenu.replaceChildren(...morceaux.filter(Boolean));
  const titre = contenu.querySelector("h1");
  document.title = page ? `${titre.textContent} - Vigia` : "Vigia";
  if (moi > 1) scrollTo(0, 0);
  if (moi > 1 && document.activeElement !== champ) titre.focus({ preventScroll: true });
}

// --- Démarrage ---

for (const [href, nom] of [["#/", "Aujourd'hui"], ...Object.entries(THEMES).map(([t, nom]) => [`#/theme/${t}`, nom])]) {
  $("#themes").append(el("a", { href, "data-nom": nom }, nom));
}
$(".evitement").addEventListener("click", (e) => { e.preventDefault(); contenu.focus(); });

let attente;
function chercher() {
  clearTimeout(attente);
  const q = champ.value.trim();
  const cible = q ? `#/recherche/${encodeURIComponent(q)}` : "#/";
  if (location.hash === cible) return;
  if (location.hash.startsWith("#/recherche/")) {
    history.replaceState(null, "", cible); // une frappe remplace la précédente dans l'historique
    afficher();
  } else location.hash = cible;
}
champ.addEventListener("input", () => { clearTimeout(attente); attente = setTimeout(chercher, 300); });
$("#recherche").addEventListener("submit", (e) => { e.preventDefault(); chercher(); champ.blur(); });
// Cette connexion dit au serveur que la page est ouverte, et annonce les nouvelles collectes.
new EventSource("/api/presence").addEventListener("veille", () => {
  if (scrollY < 100) afficher();
  else annoncer("Une nouvelle collecte est arrivée. Recharge la page pour la voir.");
});
addEventListener("hashchange", afficher);
afficher();
