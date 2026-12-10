"""
Compare quotidiennement la desserte Paris-Cherbourg du GTFS statique
national SNCF actuellement en ligne à celle de reference_paris_cherbourg.csv
(voir build_reference.py), pour repérer quand cette dernière devient
obsolète.

Le Last-Modified du zip n'est pas exploitable comme raccourci (la SNCF
régénère l'export chaque jour, même sans changement substantiel — la fenêtre
glissante de 151 jours avance d'un jour, testé le 2026-08-03) : la
comparaison complète (téléchargement ~5 Mo + lecture de stop_times.txt,
~9 s mesurées) tourne donc tous les jours, ce qui reste largement
acceptable pour un cron quotidien.

Pour éviter de réafficher le même rapport détaillé chaque jour tant que rien
n'a empiré, seule une ligne de suivi courte est loggée si l'écart par
rapport à reference_paris_cherbourg.csv (services disparus + modifiés +
nouveaux + renommés, voir comparer()) n'a pas augmenté depuis la dernière
alerte détaillée — l'écart ne peut que croître tant que la référence n'est
pas régénérée, donc ce seuil mobile suffit à ne réalerter qu'en cas
d'aggravation réelle, et se réinitialise naturellement après une
régénération (l'écart retombe près de zéro, en dessous de tout seuil
précédent).

Ne régénère JAMAIS reference_paris_cherbourg.csv automatiquement : vu
l'ampleur possible des changements (135 services disparus, 43 modifiés
observés le 2026-08-03 après seulement 3 semaines), la régénération doit
rester une décision consciente de l'utilisateur (python3 build_reference.py,
après avoir téléchargé/extrait le nouveau zip dans gtfs/), pas un
remplacement silencieux d'une donnée utilisée dans tout le projet
(collect_realtime.py, viewer.py, generer_rapport.py).

À propos de "X trains différents parmi les Y du référentiel" (tooltip de la
barre de stats globale, app_fastapi.py) : ce chiffre peut légitimement
dépasser Y (2026-08-21 : 536 observés pour 503 dans le référentiel actuel)
sans que ce soit le signe d'un problème en cours. Il porte sur TOUTE la
collecte depuis le début ("depuis le début de la collecte") : un train
observé un jour donné, quand la référence d'alors ne le connaissait pas
encore, y reste compté même après une régénération qui l'a depuis intégré.
Vérifié le 2026-08-21 : sur les ~183 trains ainsi "manquants" par rapport
au référentiel actuel, aucune observation postérieure au 17/08 — cohérent
avec de la dérive accumulée AVANT les dernières régénérations, pas un écart
qui continue à se produire aujourd'hui. Ne pas conclure trop vite à un
défaut structurel sur la seule foi de ce chiffre (erreur faite une première
fois en investiguant ce point) — vérifier la date des dernières
observations "manquantes" avant de conclure.

Usage : python verifier_gtfs.py >> verification_gtfs.log 2>&1
Cron quotidien sur la VPS (3h15, heure de Paris depuis le passage du
fuseau système à Europe/Paris) — verification_gtfs.log n'est plus remonté
vers le NAS (backup_local.sh/backup_to_nas.sh, qui faisaient ça à l'époque
du Pi collecteur, retirés le 2026-08-14) ; viewer.py le rapatrie
directement depuis la VPS (bouton "Rafraîchir"). charger_journal() et
lancer_a_distance() sont aussi importés par viewer.py (onglet "Vérification
GTFS") : ce module fait office d'annexe backend pour cet onglet, comme
perturbations.py pour Perturbations — l'UI Tkinter elle-même reste dans
viewer.py.
"""
import csv
import io
import json
import re
import subprocess
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone

from build_reference import GARES_LIGNE, GTFS_URL
from config import CHEMIN_DISTANT_VPS
from formatting import PARIS_TZ, sans_date_trip_id

META_FILE = "reference_paris_cherbourg.meta.json"
ETAT_FILE = "verification_gtfs_etat.json"
# Nombre de jours consécutifs avec "Nouveaux" > 0 avant l'alerte SMS (voir
# envoyer_sms_free_mobile) — demande explicite de l'utilisateur, 2026-08-21.
SEUIL_JOURS_ALERTE_SMS = 3
# Surveillance des causes d'annulation (voir verifier_causes_annulation).
# 5 de suite : avant la panne du 25/11/2026, deux épisodes seulement avaient
# dépassé 2 annulations sans cause d'affilée (17 et 41), la panne en a fait 18.
ETAT_CAUSES_FILE = "causes_annulation_etat.json"
SEUIL_ANNULATIONS_SANS_CAUSE = 5
# Une annulation trop récente n'est pas comptée : l'alerte SNCF qui porte sa
# cause n'est relevée qu'une fois par heure (collect_alertes.py).
DELAI_ARRIVEE_ALERTE_H = 6
REFERENCE_FILE = "reference_paris_cherbourg.csv"
LOG_FILE = "verification_gtfs.log"


def horodatage():
    # datetime.now(PARIS_TZ) plutôt que datetime.now() (naïf) : ce dernier
    # dépend du fuseau système de la machine qui exécute le cron — correct
    # tant que ça tournait sur le Pi (Europe/Paris), mais silencieusement
    # décalé de 2h (été) depuis le passage à la VPS (Etc/UTC, vérifié) —
    # repéré par l'utilisateur dans l'onglet "Vérification GTFS", 2026-08-14.
    # Les entrées déjà écrites par le Pi restent correctes ; celles déjà
    # écrites par la VPS avant ce correctif restent décalées dans le fichier
    # existant (non retouchées rétroactivement, ambigu de départager les
    # deux sans le savoir déjà).
    return datetime.now(PARIS_TZ).strftime("%Y-%m-%d %H:%M:%S")


def charger_json(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def routes_depuis_zip(zip_bytes):
    """Même logique que build_reference.trips_sur_la_ligne() + le second
    passage de main(), mais lue directement depuis le zip en mémoire (pas de
    dossier temporaire à gérer pour une vérification ponctuelle) — deux
    passages sur stop_times.txt, comme dans build_reference.py, plutôt qu'un
    seul en gardant tout en mémoire (le fichier national fait plusieurs
    dizaines de Mo décompressé). Retourne aussi feed_version (feed_info.txt
    du zip), pour l'afficher dans le log sans requête réseau séparée."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        with z.open("feed_info.txt") as f:
            feed_version = next(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")))["feed_version"]

        with z.open("stop_times.txt") as f:
            gares_par_trajet = {}
            for row in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")):
                code = row["stop_id"].rsplit("-", 1)[-1]
                gare = GARES_LIGNE.get(code)
                if gare:
                    gares_par_trajet.setdefault(row["trip_id"], set()).add(gare)
        trip_ids_retenus = {t for t, g in gares_par_trajet.items() if len(g) >= 2}

        routes = {}
        with z.open("stop_times.txt") as f:
            for row in csv.DictReader(io.TextIOWrapper(f, encoding="utf-8")):
                if row["trip_id"] in trip_ids_retenus:
                    routes.setdefault(row["trip_id"], []).append(
                        (int(row["stop_sequence"]), row["stop_id"], row["arrival_time"], row["departure_time"])
                    )
    for tid in routes:
        routes[tid].sort()
    return routes, feed_version


def routes_depuis_reference():
    """Reconstruit la même structure {trip_id: [(seq, stop_id, arr, dep)]}
    que routes_depuis_zip(), à partir de reference_paris_cherbourg.csv déjà
    généré, pour une comparaison homogène."""
    routes = {}
    with open(REFERENCE_FILE, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            routes.setdefault(row["trip_id"], []).append((
                int(row["stop_sequence"]), row["stop_id"],
                row["scheduled_arrival"], row["scheduled_departure"],
            ))
    for tid in routes:
        routes[tid].sort()
    return routes


def comparer(routes_actuelles, routes_nouvelles):
    def grouper(routes):
        g = {}
        for tid, r in routes.items():
            g.setdefault(sans_date_trip_id(tid), []).append((tid, r))
        return g

    def signature(g, cle):
        return tuple((a[1], a[2], a[3]) for a in g[cle][0][1])

    g_anc, g_nouv = grouper(routes_actuelles), grouper(routes_nouvelles)
    disparus = set(g_anc) - set(g_nouv)
    nouveaux = set(g_nouv) - set(g_anc)
    communs = set(g_anc) & set(g_nouv)

    # Rapprochement des "renommés" : la SNCF réattribue parfois le segment
    # ligne/route d'un trip_id à un service par ailleurs inchangé (ex: un
    # car de substitution détaché de la ligne principale vers une route ad
    # hoc, cas OCESN446805R1187_R constaté le 2026-08-12, mêmes arrêts et
    # horaires des deux côtés) — sans_date_trip_id() ne retire que la date
    # finale, donc ce genre de changement fait apparaître le même service
    # comme disparu ET nouveau. Rapprochement strict (mêmes arrêts + mêmes
    # horaires exacts), pas approximatif : un service réellement remplacé
    # par un autre très proche (quelques minutes d'écart, ex: 13111/3344)
    # doit rester compté en disparu+nouveau, pas être noyé ici.
    nouveaux_par_signature = {}
    for cle in nouveaux:
        nouveaux_par_signature.setdefault(signature(g_nouv, cle), []).append(cle)
    renommes = []
    for cle_disp in disparus:
        candidats = nouveaux_par_signature.get(signature(g_anc, cle_disp))
        if candidats:
            renommes.append((cle_disp, candidats.pop()))
    for cle_disp, cle_nouv in renommes:
        disparus.discard(cle_disp)
        nouveaux.discard(cle_nouv)

    identiques, exemples_modifies = 0, []
    for s in communs:
        sig_anc = tuple((a[1], a[2], a[3]) for a in g_anc[s][0][1])
        sig_nouv = tuple((a[1], a[2], a[3]) for a in g_nouv[s][0][1])
        if sig_anc == sig_nouv:
            identiques += 1
        elif len(exemples_modifies) < 3:
            exemples_modifies.append(s)

    return {
        "communs": len(communs),
        "identiques": identiques,
        "modifies": len(communs) - identiques,
        "disparus": len(disparus),
        "nouveaux": len(nouveaux),
        "renommes": len(renommes),
        "exemples_modifies": exemples_modifies,
        "exemples_disparus": sorted(disparus)[:3],
        "exemples_nouveaux": sorted(nouveaux)[:3],
        "exemples_renommes": sorted(renommes)[:3],
    }


RE_RESUME = re.compile(
    r"Vérification GTFS \(export du jour : (?P<export>\S+)\) — "
    r"référence datée du (?P<reference>\S+) : (?P<communs>\d+) communs "
    r"\((?P<identiques>\d+) identiques, (?P<modifies>\d+) modifiés\), "
    r"(?P<disparus>\d+) disparus, (?P<nouveaux>\d+) nouveaux"
    # Groupe "renommés" optionnel : absent des entrées de journal écrites
    # avant son introduction (2026-08-12) — sans ce ?, charger_journal()
    # perdrait les champs structurés (communs/identiques/...) de tout
    # l'historique existant, pas seulement des nouvelles entrées.
    r"(?:, (?P<renommes>\d+) renommés)?\."
)


def charger_journal(chemin=LOG_FILE):
    """Parse verification_gtfs.log en une liste d'entrées — une par
    exécution de main(), délimitées par les lignes "[AAAA-MM-JJ HH:MM:SS]
    ...". Le fichier lui-même est écrit en ajout donc chronologique
    croissant ; c'est à l'appelant (viewer.py) d'inverser l'ordre s'il veut
    le plus récent en premier.

    Chaque entrée contient toujours "horodatage" et "texte" (le bloc brut,
    pour affichage détaillé). Si la ligne de résumé a le format attendu
    (RE_RESUME), les champs sont aussi extraits individuellement (communs,
    identiques, modifies, disparus, nouveaux, renommes, export, reference,
    aggrave) — utilisé par viewer.py pour un affichage en tableau. Une
    entrée d'échec (serveur SNCF injoignable) n'a pas ces champs : le
    tableau doit gérer leur absence. "renommes" vaut 0 pour les entrées
    écrites avant son introduction (voir RE_RESUME)."""
    try:
        with open(chemin, encoding="utf-8") as f:
            contenu = f.read()
    except FileNotFoundError:
        return []

    entrees = []
    bloc_courant, horodatage_courant = [], None
    for ligne in contenu.splitlines():
        m = re.match(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]", ligne)
        if m:
            if horodatage_courant is not None:
                entrees.append(_construire_entree(horodatage_courant, bloc_courant))
            horodatage_courant, bloc_courant = m.group(1), [ligne]
        elif horodatage_courant is not None:
            bloc_courant.append(ligne)
    if horodatage_courant is not None:
        entrees.append(_construire_entree(horodatage_courant, bloc_courant))
    return entrees


def _construire_entree(horodatage, bloc):
    texte = "\n".join(bloc).strip()
    entree = {"horodatage": horodatage, "texte": texte}
    m = RE_RESUME.search(texte)
    if m:
        entree.update({
            "export": m["export"],
            "reference": m["reference"],
            "communs": int(m["communs"]),
            "identiques": int(m["identiques"]),
            "modifies": int(m["modifies"]),
            "disparus": int(m["disparus"]),
            "nouveaux": int(m["nouveaux"]),
            "renommes": int(m["renommes"]) if m["renommes"] else 0,
            "aggrave": "Exemples de services" in texte,
        })
    return entree


def lancer_a_distance(hote, chemin_distant=CHEMIN_DISTANT_VPS, timeout=30):
    """Exécute verifier_gtfs.py sur le serveur distant par SSH (même
    commande que le cron quotidien, y compris l'ajout au log distant) —
    pour le bouton "Lancer la vérification maintenant" de viewer.py. Ce
    serveur reste la seule source de vérité pour verification_gtfs.log
    (comme pour observations.db) : viewer.py doit re-rapatrier le fichier
    par rsync après cet appel plutôt que d'écrire dans sa propre copie
    locale. hote générique (pas "pi_host") : appelée avec VPS_HOST depuis
    le 2026-08-13 (la VPS remplace le Pi). Retourne True/False.

    Import de ssh_utils DIFFÉRÉ (pas en tête de fichier) : ce module tourne
    aussi en cron sur la VPS (main(), 03:15), qui n'appelle jamais cette
    fonction — un import en tête de fichier serait quand même évalué à
    chaque lancement du cron et planterait si ssh_utils.py n'y est pas
    déployé (il ne l'est pas, ce fichier est PC-only)."""
    from ssh_utils import executer_ssh

    commande = f"cd {chemin_distant} && .venv/bin/python verifier_gtfs.py >> {LOG_FILE} 2>&1"
    try:
        executer_ssh(hote, commande, timeout, check=True, text=False)
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return False


def envoyer_sms_free_mobile(message):
    """Best-effort (même philosophie que fetch_weather, collect_realtime.py) :
    un échec d'envoi ne doit jamais faire planter la vérification GTFS
    elle-même. urllib.request, comme le reste de ce fichier (pas requests).
    FREE_MOBILE_USER/FREE_MOBILE_PASS : voir config.example.py — jamais
    logués en clair ici, même en cas d'échec.

    Messages internes SANS préfixe "[horodatage]" (contrairement au reste
    du fichier) : charger_journal() démarre une toute nouvelle entrée
    d'historique à chaque ligne préfixée ainsi, quel que soit son contenu —
    un message ici deviendrait donc sa propre entrée fantôme, classée
    "Échec" à tort (elle ne contient jamais "X communs"), même si la
    vérification GTFS elle-même a parfaitement réussi. Sans préfixe, la
    ligne est simplement rattachée comme texte de détail à l'entrée en
    cours (celle du résumé, imprimé juste avant par main()) — repéré par
    l'utilisateur sur l'onglet Vérification GTFS, 2026-09-07."""
    try:
        from config import FREE_MOBILE_USER, FREE_MOBILE_PASS
    except ImportError:
        print("Alerte SMS : FREE_MOBILE_USER/FREE_MOBILE_PASS absents de config.py, SMS non envoyé.")
        return
    params = urllib.parse.urlencode({"user": FREE_MOBILE_USER, "pass": FREE_MOBILE_PASS, "msg": message})
    try:
        # 30s : la réponse HTTP de smsapi.free-mobile.fr depuis la VPS peut
        # mettre plus de 15s à revenir, alors que le SMS part bien avant —
        # un timeout à 15s faisait logger un faux "échec d'envoi" pour un
        # SMS pourtant bien reçu (repéré par l'utilisateur en testant le
        # même mécanisme côté collect_realtime.py, 2026-09-04).
        with urllib.request.urlopen(f"https://smsapi.free-mobile.fr/sendmsg?{params}", timeout=30) as r:
            if r.status == 200:
                print("Alerte SMS envoyée.")
            else:
                print(f"Alerte SMS : réponse inattendue (code {r.status}).")
    except Exception as e:
        print(f"Alerte SMS : échec d'envoi ({e}).")


def verifier_causes_annulation(maintenant=None):
    """SMS unique par épisode quand les dernières annulations sont toutes sans
    cause : la source a probablement changé (Navitia muette depuis le
    25/11/2026, constaté seulement le 10/12 ; même risque si la SNCF change le
    titre de ses alertes, voir perturbations._causes_depuis_alertes). Réarmé
    dès que l'annulation la plus récente a de nouveau une cause. Messages sans
    préfixe "[horodatage]", voir envoyer_sms_free_mobile."""
    try:
        from perturbations import charger_evenements

        maintenant = maintenant or datetime.now(timezone.utc)
        limite = (maintenant - timedelta(hours=DELAI_ARRIVEE_ALERTE_H)).isoformat()
        evenements = charger_evenements()
        annulations = evenements[
            (evenements["type"] == "trajet_annule") & (evenements["poll_time"] <= limite)
        ].drop_duplicates(["trip_id", "start_date"]).sort_values("poll_time")
        if annulations.empty:
            return
        sans_cause = 0
        for cause in reversed(annulations["cause"].tolist()):
            if cause:
                break
            sans_cause += 1

        envoyee = charger_json(ETAT_CAUSES_FILE).get("alerte_sms_envoyee", False)
        if sans_cause == 0:
            envoyee = False
        elif sans_cause >= SEUIL_ANNULATIONS_SANS_CAUSE and not envoyee:
            envoyer_sms_free_mobile(
                f"Causes d'annulation : les {sans_cause} dernières annulations sont sans cause "
                f"— vérifier Navitia (api.sncf.com/v1) et le format des alertes SNCF "
                f"(proxy.transport.data.gouv.fr/resource/sncf-gtfs-rt-service-alerts)."
            )
            envoyee = True
        with open(ETAT_CAUSES_FILE, "w", encoding="utf-8") as f:
            json.dump({"alerte_sms_envoyee": envoyee, "sans_cause": sans_cause}, f, indent=2)
    except Exception as e:
        print(f"Surveillance des causes d'annulation : échec ({e}).")


def main():
    ancien_version = charger_json(META_FILE).get("feed_version", "inconnue")

    try:
        with urllib.request.urlopen(GTFS_URL, timeout=120) as r:
            zip_bytes = r.read()
    except OSError as e:
        print(f"[{horodatage()}] Vérification GTFS — échec (impossible de contacter le serveur SNCF : {e}).")
        return

    routes_nouvelles, nouvelle_version = routes_depuis_zip(zip_bytes)
    resultat = comparer(routes_depuis_reference(), routes_nouvelles)
    # renommés compte pour 1 (pas 2) dans l'écart : un service juste
    # renommé (mêmes arrêts/horaires, voir comparer()) reste un signal que
    # la référence date un peu, mais un signal plus faible qu'un vrai
    # disparu+nouveau distinct — double-compter gonflerait l'écart pour un
    # seul changement réel.
    ecart = resultat["disparus"] + resultat["modifies"] + resultat["nouveaux"] + resultat["renommes"]

    etat = charger_json(ETAT_FILE)
    dernier_ecart_signale = etat.get("dernier_ecart_signale", -1)
    if etat.get("reference") != ancien_version:
        # La référence a changé depuis la dernière alerte mémorisée (une
        # régénération a eu lieu) : le seuil ne correspond plus à rien de
        # pertinent — sans ce reset, une régénération qui ramène l'écart à 0
        # laisserait quand même le seuil à son ancienne valeur élevée (ex.
        # 207), et il faudrait alors dépasser à nouveau ce chiffre avant la
        # moindre nouvelle alerte, potentiellement des semaines même si
        # "Nouveaux" recommence à monter — repéré par l'utilisateur,
        # 2026-08-03.
        dernier_ecart_signale = -1

    ligne_resume = (
        f"[{horodatage()}] Vérification GTFS (export du jour : {nouvelle_version}) — "
        f"référence datée du {ancien_version} : {resultat['communs']} communs "
        f"({resultat['identiques']} identiques, {resultat['modifies']} modifiés), "
        f"{resultat['disparus']} disparus, {resultat['nouveaux']} nouveaux, "
        f"{resultat['renommes']} renommés."
    )

    # Compteur de jours consécutifs avec "Nouveaux" > 0 + garde-fou d'envoi
    # unique par épisode — indépendant du seuil mobile ci-dessus (ecart peut
    # ne pas empirer un jour donné tout en ayant "Nouveaux" > 0 depuis
    # plusieurs jours). Recalculé et réécrit à CHAQUE exécution, contrairement
    # à dernier_ecart_signale (voir plus bas, écriture unique en fin de
    # fonction) — sinon ce compteur ne persisterait pas les jours "calmes"
    # (ecart <= dernier_ecart_signale), qui sortaient auparavant par un
    # `return` précoce avant toute réécriture de ETAT_FILE.
    if resultat["nouveaux"] > 0:
        jours_consecutifs_nouveaux = etat.get("jours_consecutifs_nouveaux", 0) + 1
    else:
        jours_consecutifs_nouveaux = 0

    alerte_sms_envoyee = etat.get("alerte_sms_envoyee", False)
    if jours_consecutifs_nouveaux == 0:
        alerte_sms_envoyee = False  # réarme pour un futur épisode
    envoyer_sms = jours_consecutifs_nouveaux >= SEUIL_JOURS_ALERTE_SMS and not alerte_sms_envoyee

    # Résumé imprimé AVANT l'envoi du SMS (ci-dessous) : envoyer_sms_free_
    # mobile fait un appel réseau qui peut prendre plusieurs secondes, et
    # ses propres messages n'ont plus de préfixe "[horodatage]" (voir son
    # docstring) pour être rattachés à CETTE entrée plutôt que de démarrer
    # la leur — encore faut-il qu'une entrée soit déjà ouverte, d'où cet
    # ordre.
    if ecart <= dernier_ecart_signale:
        print(f"{ligne_resume} Pas d'aggravation depuis la dernière alerte, "
              f"régénération toujours en attente si tu veux la faire.")
    else:
        print(ligne_resume)
        if resultat["exemples_modifies"]:
            print("  Exemples de services modifiés :")
            for s in resultat["exemples_modifies"]:
                print(f"    {s}")
        if resultat["exemples_renommes"]:
            print("  Exemples de services renommés (mêmes arrêts/horaires, identifiant changé) :")
            for ancien, nouveau in resultat["exemples_renommes"]:
                print(f"    {ancien}")
                print(f"    -> {nouveau}")
        if resultat["exemples_disparus"]:
            print("  Exemples de services disparus :")
            for s in resultat["exemples_disparus"]:
                print(f"    {s}")
        if resultat["exemples_nouveaux"]:
            print("  Exemples de services nouveaux :")
            for s in resultat["exemples_nouveaux"]:
                print(f"    {s}")
        print("  Vérifier si une régénération est nécessaire (voir comparaison ci-dessus) : "
              "télécharger le nouveau GTFS puis python3 build_reference.py")
        print()
        dernier_ecart_signale = ecart

    if envoyer_sms:
        envoyer_sms_free_mobile(
            f"Vérification GTFS : « Nouveaux » > 0 depuis {jours_consecutifs_nouveaux} "
            f"jours consécutifs ({resultat['nouveaux']} aujourd'hui) — référentiel "
            f"probablement à régénérer."
        )
        alerte_sms_envoyee = True

    with open(ETAT_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "dernier_ecart_signale": dernier_ecart_signale, "reference": ancien_version,
            "jours_consecutifs_nouveaux": jours_consecutifs_nouveaux,
            "alerte_sms_envoyee": alerte_sms_envoyee,
        }, f, indent=2)


if __name__ == "__main__":
    main()
    # Hors de main() : doit tourner même si le GTFS SNCF est injoignable.
    verifier_causes_annulation()
