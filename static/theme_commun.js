// Helpers partagés par graphique.js/train.js/jour_heure.js — étaient
// dupliqués à l'identique dans chacun (les 3 scripts partagent le même
// scope global, chargés ensemble sur toutes les pages, voir base.html) ;
// regroupés ici et chargé en premier, plutôt que triplés (audit
// static/+templates/, 2026-08-10).

function couleurTheme(nomVariable) {
    return getComputedStyle(document.documentElement).getPropertyValue(nomVariable).trim();
}

// Fond de légende semi-transparent (demande explicite de l'utilisateur,
// 2026-08-09) : couleurTheme() renvoie une couleur pleine (#rrggbb), pas
// directement utilisable comme bgcolor semi-transparent — reconvertie ici
// en rgba(). Pas utilisée par jour_heure.js (pas de légende sur ces
// graphiques), seulement par graphique.js/train.js.
function couleurThemeAlpha(nomVariable, alpha) {
    const hex = couleurTheme(nomVariable).replace("#", "");
    const r = Number.parseInt(hex.substring(0, 2), 16);
    const g = Number.parseInt(hex.substring(2, 4), 16);
    const b = Number.parseInt(hex.substring(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

// pasYGraphique/pasYJourHeure (audit .js, 2026-08-31) : mêmes paliers,
// dupliqués à l'identique dans graphique.js et jour_heure.js — regroupés
// ici pour la même raison que couleurTheme ci-dessus. Paliers plus fins
// que train.js (0.5/1/2 min) : "retard moyen" est une moyenne, pas un
// retard brut — pas restreinte aux multiples de 5 min comme les valeurs de
// "Suivi d'un train" (voir mémoire du projet), une valeur courante genre
// 2-3 min n'aurait sinon qu'une seule graduation visible ("0") avec un pas
// de 5.
// Paliers [maximum de l'axe, pas de graduation], dans l'ordre croissant ;
// pasParPaliers sert aussi à calculerTicksY (train.js), avec ses propres
// paliers (remplace des ternaires imbriquées, SonarQube, 2026-12-04).
const PALIERS_PAS_Y = [[2, 0.5], [5, 1], [10, 2], [20, 5], [50, 10], [100, 20], [200, 50]];

function pasParPaliers(maxY, paliers, pasAuDela) {
    const palier = paliers.find(([limite]) => maxY <= limite);
    return palier ? palier[1] : pasAuDela;
}

function pasYAxe(maxY) {
    return pasParPaliers(maxY, PALIERS_PAS_Y, 100);
}

function calculerTicksYAxe(maxY) {
    const pas = pasYAxe(maxY);
    const vals = [];
    for (let v = 0; v <= maxY + pas; v += pas) vals.push(Math.round(v * 100) / 100);
    return vals;
}
