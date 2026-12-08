// Onglet Bilan (templates/_bilan.html) : affiche le détail mois par mois de
// la gare choisie sur la frise. Tout le contenu est déjà dans la page (un
// bloc caché par gare) : rien à redemander au serveur.

function choisirGareBilan(bouton) {
    const indice = bouton.dataset.i;
    document.querySelectorAll(".bilan-gare").forEach((b) => {
        b.classList.toggle("choisie", b.dataset.i === indice);
    });
    document.querySelectorAll(".bilan-detail").forEach((bloc) => {
        bloc.hidden = bloc.dataset.i !== indice;
    });
}

// Survol : seulement avec une vraie souris — sur écran tactile, le premier
// toucher déclenche aussi mouseenter, ce qui doublerait le clic.
function survolerGareBilan(bouton) {
    if (globalThis.matchMedia("(hover: hover)").matches) choisirGareBilan(bouton);
}
