// Bascule thème clair/sombre — même clé localStorage "theme" que
// basculerTheme() côté desktop (base.html), pour rester cohérent si
// l'utilisateur visite les deux versions sur le même navigateur. Pas de
// bascule visuelle des icônes à faire ici : gérée en CSS pur via
// [data-theme] (voir mobile.css), déjà à jour au prochain repaint.
function basculerThemeMobile() {
    const actuel = document.documentElement.dataset.theme || "dark";
    const nouveau = actuel === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = nouveau;
    localStorage.setItem("theme", nouveau);
}

// Bascule d'onglet mobile — même principe que activerOnglet (base.html,
// desktop), en plus simple (pas de filtres partagés à masquer/afficher).
// Écran Bilan (_mobile_bilan.html) : bascule Vers Cherbourg / Vers Paris de
// la liste des liaisons, côté client (les deux listes sont déjà dans la page).
function basculerSensBilanMobile(bouton, index) {
    bouton.parentElement.querySelectorAll("button").forEach((b) => b.classList.toggle("actif", b === bouton));
    document.querySelectorAll(".mobile-bilan-liste").forEach((liste) => {
        liste.hidden = liste.dataset.sens !== String(index);
    });
}

function activerOngletMobile(bouton, nom) {
    document.getElementById("mobile-ecran-actif").value = nom;
    document.querySelectorAll(".mobile-onglet").forEach((b) => b.classList.remove("actif"));
    bouton.classList.add("actif");
}

// Formulaire "Quel train prenez-vous habituellement ?" (_mobile_choix_train.html,
// écrans "Mon train"/Favoris) — un changement de Gare de départ invalide Jour/
// Heure/le train déjà résolu (choisis pour l'ancien trajet), sans qu'aucun
// événement "change" ne se déclenche dessus tout seul (htmx ne fait que
// remplacer les <option> de la Gare d'arrivée). Repéré en usage réel
// (2026-08-26) : changer de gare d'arrivée ou de départ après avoir déjà
// résolu un train laissait l'ancienne liste d'heures, et l'ancienne carte
// affichée, sans lien avec le nouveau trajet en cours de saisie.
function reinitialiserApresGareDepart(mode) {
    const jour = document.getElementById("mobile-choix-jour-" + mode);
    const heure = document.getElementById("mobile-choix-heure-" + mode);
    if (jour) jour.value = "";
    if (heure) heure.innerHTML = '<option value="" selected disabled hidden>Choisissez…</option>';
    viderCandidatsTrain(mode);
}

function viderCandidatsTrain(mode) {
    const candidats = document.getElementById("mobile-candidats-" + mode);
    if (candidats) candidats.innerHTML = "";
}

// Même placeholder que rafraichirFavoris (ci-dessous) : affiché immédiatement
// au clic sur un candidat, avant que la réponse de /mobile/carte_train
// n'arrive (htmx ne touche pas au contenu de la cible tant que la requête est
// en cours — sans ce placeholder, l'écran restait vide pendant le chargement).
function afficherChargementCarte(id) {
    const el = document.getElementById(id);
    if (el) el.innerHTML = '<div class="mobile-carte"><p class="mobile-info">Chargement…</p></div>';
}

// Favoris (écran Favoris) — stockage 100% côté client (localStorage), pas de
// compte utilisateur dans l'appli (voir plan d'implémentation). Un favori est
// {gare, heure, train, train_affiche, destination} ; les stats affichées sont
// récupérées en direct via /mobile/carte_train (même route que "Mon train"),
// rien n'est recalculé/mis en cache côté client.
const CLE_FAVORIS_MOBILE = "mobile_favoris";

function chargerFavoris() {
    try {
        return JSON.parse(localStorage.getItem(CLE_FAVORIS_MOBILE)) || [];
    } catch {
        return [];
    }
}

function sauvegarderFavoris(liste) {
    try {
        localStorage.setItem(CLE_FAVORIS_MOBILE, JSON.stringify(liste));
        return true;
    } catch {
        afficherToastMobile("Impossible d'enregistrer (stockage local indisponible).");
        return false;
    }
}

function ajouterFavori(favori) {
    const liste = chargerFavoris();
    liste.push(favori);
    if (!sauvegarderFavoris(liste)) return;
    afficherToastMobile("Trajet ajouté aux favoris.");
    rafraichirFavoris();
    mettreAJourCompteurFavoris();
}

function supprimerFavori(indice) {
    const liste = chargerFavoris();
    liste.splice(indice, 1);
    sauvegarderFavoris(liste);
    rafraichirFavoris();
    mettreAJourCompteurFavoris();
}

// Nombre de favoris à côté du libellé de l'onglet (#compteur-favoris,
// mobile_base.html) — appelée directement dans ajouterFavori/supprimerFavori
// plutôt que depuis rafraichirFavoris, qui sort tôt (`if (!conteneur)
// return;`) quand l'onglet Favoris n'est pas affiché, ce qui masquerait le
// compteur du nav alors qu'on ajoute justement souvent un favori depuis
// l'écran "Mon train". Appelée aussi une fois au chargement (voir bas de
// fichier) — mobile.js est chargé dans <head> (avant le <nav>, contrairement
// à recherche-livre-isbn où le script est en fin de <body>), donc ce premier
// appel doit attendre DOMContentLoaded pour trouver #compteur-favoris.
function mettreAJourCompteurFavoris() {
    const compteur = document.getElementById("compteur-favoris");
    if (!compteur) return;
    const nombre = chargerFavoris().length;
    compteur.textContent = nombre ? `(${nombre})` : "";
}

function rafraichirFavoris() {
    const conteneur = document.getElementById("mobile-favoris-liste");
    if (!conteneur) return;
    const liste = chargerFavoris();
    if (liste.length === 0) {
        conteneur.innerHTML = '<p class="mobile-info">Aucun favori enregistré.</p>';
        return;
    }
    conteneur.innerHTML = liste.map((f, i) => `
        <div class="mobile-favori-bloc">
            <button class="mobile-favori-retirer" onclick="supprimerFavori(${i})" title="Retirer des favoris">✕</button>
            <div class="mobile-carte-train-wrapper"
                 hx-get="/mobile/carte_train?train=${encodeURIComponent(f.train)}&gare=${encodeURIComponent(f.gare)}&heure=${encodeURIComponent(f.heure)}&destination=${encodeURIComponent(f.destination)}&mode=favori"
                 hx-trigger="load" hx-target="this" hx-swap="innerHTML">
                <div class="mobile-carte"><p class="mobile-info">Chargement…</p></div>
            </div>
        </div>
    `).join("");
    // Indispensable : le HTML injecté hors d'une réponse htmx (innerHTML
    // direct) n'est pas auto-scanné par htmx pour ses attributs hx-*.
    htmx.process(conteneur);
}

// Dernier train résolu sur "Mon train" (écran "accueil") — même mécanisme
// que les Favoris ci-dessus (localStorage, un seul objet au lieu d'une
// liste), pour ne pas perdre la recherche en cours en changeant d'onglet
// puis en revenant (repéré en usage réel, 2026-08-28 : le formulaire
// repartait à zéro à chaque retour sur l'onglet).
const CLE_DERNIER_TRAIN_MOBILE = "mobile_dernier_train";

function chargerDernierTrain() {
    try {
        return JSON.parse(localStorage.getItem(CLE_DERNIER_TRAIN_MOBILE));
    } catch {
        return null;
    }
}

function sauvegarderDernierTrain(info) {
    try {
        localStorage.setItem(CLE_DERNIER_TRAIN_MOBILE, JSON.stringify(info));
    } catch {
        // Silencieux : juste un confort de retour sur l'onglet, pas grave
        // si le stockage local est indisponible (contrairement à un
        // favori explicitement demandé par l'utilisateur, voir sauvegarderFavoris).
    }
}

// Appelée au chargement de l'écran "Mon train" (_mobile_accueil.html) —
// même schéma que rafraichirFavoris (placeholder "Chargement…" + htmx.process),
// juste réutilisé pour une seule carte au lieu d'une liste.
function restaurerDernierTrain() {
    const conteneur = document.getElementById("mobile-dernier-train");
    if (!conteneur) return;
    const info = chargerDernierTrain();
    if (!info) return;
    conteneur.innerHTML = `
        <div class="mobile-carte-train-wrapper"
             hx-get="/mobile/carte_train?train=${encodeURIComponent(info.train)}&gare=${encodeURIComponent(info.gare)}&gare_depart=${encodeURIComponent(info.gare_depart)}&heure=${encodeURIComponent(info.heure)}&destination=${encodeURIComponent(info.destination)}&mode=accueil"
             hx-trigger="load" hx-target="this" hx-swap="innerHTML">
            <div class="mobile-carte"><p class="mobile-info">Chargement…</p></div>
        </div>
    `;
    htmx.process(conteneur);
    const formulaire = document.getElementById("mobile-formulaire-accueil");
    if (formulaire) formulaire.style.display = "none";
}

// Bouton "Nouvelle recherche" (_mobile_carte_stats.html, dans la même rangée
// qu'"Ajouter aux favoris") — vit désormais DANS la carte du train (résolu ou
// restauré), pas dans un bouton à part au-dessus du formulaire : un rechargement
// complet de l'onglet est plus simple et fiable que de deviner quel conteneur
// vider selon qu'on vient d'une résolution fraîche (#mobile-carte-train) ou
// d'un train restauré (#mobile-dernier-train, voir restaurerDernierTrain).
function nouvelleRechercheTrain() {
    localStorage.removeItem(CLE_DERNIER_TRAIN_MOBILE);
    htmx.ajax("GET", "/mobile/contenu?ecran=accueil", {target: "#mobile-contenu", swap: "innerHTML"});
}

function afficherToastMobile(message) {
    const toast = document.createElement("div");
    toast.className = "mobile-toast";
    toast.textContent = message;
    document.body.appendChild(toast);
    setTimeout(() => toast.remove(), 2500);
}

// Détail d'un jour (barre du mini-graphique OU ligne de la liste "Retards
// constatés", carte de stats train) — tap tactile n'ayant pas d'équivalent
// au survol souris (title=), remplacé par une modale plutôt qu'un toast
// (qui reste réservé aux confirmations Favoris) : contenu à lire posément
// (horaire, contexte, météo), pas une notification éphémère. Tous les
// champs textuels (horaireTexte/contexteTexte) sont déjà formatés côté
// serveur (calculer_carte_stats_train_sql) — cette fonction ne fait
// qu'assembler le HTML, jamais de mise en forme de données ici. Champs
// optionnels transmis en chaîne vide ('') par le template quand absents
// (ex: train hors référentiel, retard inconnu à cette gare précise ce
// jour-là) — chaque section n'est incluse que si sa donnée est présente,
// plutôt que d'afficher un champ vide.
function afficherModaleJour(info) {
    const texteRetard = info.retardMin === 0 ? "À l'heure" : `+${info.retardMin} min`;
    // classe vaut "verte"/"orange"/"rouge" (mobile-barre-{{ classe }}), mais
    // mobile-etat-* attend "vert" sans e (mobile-etat-vert/-orange/-rouge) —
    // seule "verte" a besoin d'être normalisée.
    const classeEtat = info.classe === "verte" ? "vert" : info.classe;

    const blocs = [];
    if (info.horaireTexte) {
        blocs.push(`
            <div class="mobile-modale-bloc">
                <p class="mobile-modale-bloc-label">Horaire</p>
                <p class="mobile-modale-bloc-val">${info.horaireTexte}</p>
            </div>
        `);
    }
    if (info.contexteTexte) {
        blocs.push(`
            <div class="mobile-modale-bloc">
                <p class="mobile-modale-bloc-label">Contexte</p>
                <p class="mobile-modale-bloc-val">${info.contexteTexte}</p>
            </div>
        `);
    }
    if (info.meteoTemp !== "" || info.meteoPluie !== "" || info.meteoVent !== "") {
        blocs.push(`
            <div class="mobile-modale-bloc">
                <p class="mobile-modale-bloc-label">Météo ce jour-là</p>
                <div class="mobile-modale-meteo">
                    ${info.meteoTemp !== "" ? `<div><div class="mobile-modale-meteo-val">${info.meteoTemp}°</div><div class="mobile-modale-meteo-unite">température</div></div>` : ""}
                    ${info.meteoPluie !== "" ? `<div><div class="mobile-modale-meteo-val">${info.meteoPluie} mm</div><div class="mobile-modale-meteo-unite">pluie</div></div>` : ""}
                    ${info.meteoVent !== "" ? `<div><div class="mobile-modale-meteo-val">${info.meteoVent} km/h</div><div class="mobile-modale-meteo-unite">vent</div></div>` : ""}
                </div>
            </div>
        `);
    }

    const fond = document.createElement("div");
    fond.className = "mobile-modale-fond";
    fond.innerHTML = `
        <div class="mobile-modale">
            <button class="mobile-modale-fermer" aria-label="Fermer">✕</button>
            <p class="mobile-modale-date">${info.date}</p>
            <p class="mobile-modale-gare">${info.gare}</p>
            <p class="mobile-modale-retard mobile-etat-${classeEtat}">${texteRetard}</p>
            ${blocs.length ? `<div class="mobile-modale-separateur"></div>${blocs.join("")}` : ""}
        </div>
    `;
    const fermer = () => fond.remove();
    fond.addEventListener("click", (e) => { if (e.target === fond) fermer(); });
    fond.querySelector(".mobile-modale-fermer").addEventListener("click", fermer);
    document.body.appendChild(fond);
}

// Aide mobile — contenu fixe (pas de données serveur), rendu par le serveur
// dans _mobile_aide.html (inclus une fois par mobile_base.html, caché par
// défaut) : ce fichier ne fait qu'afficher/masquer le bloc, jamais de
// construction de HTML ici (convention "template idiot" du reste de l'appli).
function afficherAideMobile() {
    document.getElementById("mobile-aide").style.display = "flex";
}

function masquerAideMobile() {
    document.getElementById("mobile-aide").style.display = "none";
}

// mobile.js est chargé en <head> (avant le <nav> du bas de page) : le nav
// n'existe pas encore tant que le HTML du <body> n'a pas fini de se
// construire, donc ce premier calcul du compteur de favoris doit attendre
// DOMContentLoaded plutôt qu'un simple appel direct ici.
document.addEventListener("DOMContentLoaded", mettreAJourCompteurFavoris);
