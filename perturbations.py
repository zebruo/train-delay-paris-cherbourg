"""
Tout ce qui concerne l'onglet "Perturbations" de viewer.py : chargement
des alertes SNCF officielles (alertes.csv, alimenté par collect_alertes.py)
et détection des arrêts supprimés / trajets annulés dans le flux temps réel
(alimenté par collect_realtime.py) — aucune dépendance à Tkinter, testable
seul en ligne de commande, importé à la fois côté collecteur (écriture) et
côté viewer.py (lecture/affichage).

Les arrêts supprimés/trajets annulés sont un événement différent des alertes
SNCF officielles (pas de plage de dates ni de gares concernées, juste un
train + une date précise) — d'où un fichier dédié, PERTURBATIONS_FILE,
plutôt que de les mélanger dans alertes.csv.
"""
import csv
import html
import os
import re
from datetime import datetime, timezone

import pandas as pd
from google.transit import gtfs_realtime_pb2

from formatting import format_numero_train, sans_date_trip_id
from navitia import recuperer_cause_annulation

CANCELED = gtfs_realtime_pb2.TripDescriptor.CANCELED
SKIPPED = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate.SKIPPED

LOCAL_ALERTES = "alertes.csv"
PERTURBATIONS_FILE = "perturbations_detectees.csv"
# "cause" : uniquement pour les trajet_annule (voir enregistrer_evenements),
# toujours "" pour arret_supprime (rempli par le restval de DictWriter).
PERTURBATIONS_FIELDNAMES = ["poll_time", "type", "trip_id", "start_date", "train", "gare", "cause"]


def charger_alertes(fichier=LOCAL_ALERTES):
    """Charge alertes.csv (travaux/perturbations SNCF recoupées par gare de
    la ligne, voir collect_alertes.py) — absence de fichier ou corruption
    traitées comme "aucune alerte connue" plutôt qu'une erreur : contrairement
    à observations.csv, ce n'est qu'un complément, pas la donnée centrale de
    l'appli (peut légitimement ne pas encore exister sur le Pi tant que
    collect_alertes.py n'y est pas déployé)."""
    colonnes = ["id", "gares", "cause", "effet", "debut", "fin", "texte", "description", "poll_time"]
    try:
        alertes = pd.read_csv(fichier)
    except (FileNotFoundError, pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError):
        alertes = pd.DataFrame(columns=colonnes)
    alertes["debut"] = pd.to_datetime(alertes["debut"], utc=True, errors="coerce")
    alertes["fin"] = pd.to_datetime(alertes["fin"], utc=True, errors="coerce")
    return alertes


def detecter_evenements(feed, trip_ids_connus, stop_names):
    """Repère, dans un FeedMessage GTFS-RT déjà décodé, les arrêts supprimés
    et les trajets entièrement annulés — seulement pour les trajets de notre
    ligne (trip_ids_connus, indexés par sans_date_trip_id — voir
    formatting.py et collect_realtime.load_reference_data()). Deux champs
    GTFS-RT distincts à vérifier, pas un seul : un trajet annulé
    (trip.schedule_relationship = CANCELED) ne liste généralement AUCUN
    arrêt un par un dans stop_time_update, contrairement à un arrêt
    supprimé isolé sur un trajet qui continue par ailleurs
    (stop_time_update.schedule_relationship = SKIPPED, arrêt par arrêt) —
    se limiter au second cas raterait donc les annulations complètes (voir
    mémoire du projet, 2026-07-31). Retourne une liste de dicts prêts à
    écrire via enregistrer_evenements()."""
    poll_time = datetime.now(timezone.utc).isoformat()
    evenements = []
    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue
        trip = entity.trip_update.trip
        if sans_date_trip_id(trip.trip_id) not in trip_ids_connus:
            continue
        train = trip.trip_id.split(":")[0]

        if trip.schedule_relationship == CANCELED:
            evenements.append({
                "poll_time": poll_time, "type": "trajet_annule",
                "trip_id": trip.trip_id, "start_date": trip.start_date,
                "train": train, "gare": "",
            })
            continue  # un trajet annulé n'a normalement pas d'arrêts détaillés

        for stu in entity.trip_update.stop_time_update:
            if stu.schedule_relationship == SKIPPED:
                evenements.append({
                    "poll_time": poll_time, "type": "arret_supprime",
                    "trip_id": trip.trip_id, "start_date": trip.start_date,
                    "train": train, "gare": stop_names.get(stu.stop_id, stu.stop_id),
                })
    return evenements


def enregistrer_evenements(evenements, fichier=PERTURBATIONS_FILE):
    """Ajoute les événements réellement nouveaux à fichier — un arrêt
    supprimé ou un trajet annulé reste visible dans le flux sur plusieurs
    sondages consécutifs (toutes les 5 min) tant que la situation ne change
    pas ; sans dédoublonnage, le même événement se réécrirait à chaque
    passage du collecteur. Clé de dédoublonnage : (type, trip_id,
    start_date, gare) — pas poll_time, qui change à chaque sondage."""
    if not evenements:
        return 0

    deja_connus = set()
    if os.path.isfile(fichier):
        with open(fichier, encoding="utf-8") as f:
            for row in csv.DictReader(f):
                deja_connus.add((row["type"], row["trip_id"], row["start_date"], row["gare"]))

    nouveaux = [
        e for e in evenements
        if (e["type"], e["trip_id"], e["start_date"], e["gare"]) not in deja_connus
    ]
    if not nouveaux:
        return 0

    # Un seul appel Navitia par annulation réellement nouvelle (nouveaux
    # vient d'être dédoublonné ci-dessus) — jamais à chaque sondage (5 min)
    # d'une même annulation encore visible dans le flux (voir navitia.py :
    # quota développeur limité, et la cause ne change pas une fois publiée).
    # format_numero_train indispensable : e["train"] vaut le préfixe brut du
    # trip_id (ex: "OCESN852332F1187_F", voir detecter_evenements ci-dessus),
    # jamais le numéro nu ("852332") qu'attend le paramètre headsign de
    # Navitia — sans cette conversion, chaque appel échoue en 404 (bug réel,
    # 2026-09-23 : les 55 annulations d'un mouvement social national sont
    # toutes restées sans cause à cause de cet oubli, jamais détecté avant
    # faute d'un vrai train annulé pour tester en conditions réelles).
    for e in nouveaux:
        if e["type"] == "trajet_annule":
            e["cause"] = recuperer_cause_annulation(format_numero_train(e["train"]), e["start_date"])

    fichier_existe = os.path.isfile(fichier)
    with open(fichier, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=PERTURBATIONS_FIELDNAMES)
        if not fichier_existe:
            writer.writeheader()
        writer.writerows(nouveaux)
    return len(nouveaux)


# Motif d'une alerte SNCF : « … Motif: Panne d'une installation en gare.
# Restez informés sur le site NOMAD TRAIN… » — on garde la phrase après
# « Motif », sans la formule fixe qui suit.
_MOTIF_ALERTE = re.compile(r"Motif\s*:\s*(.+?)\s*(?:\.\s*)?(?:Restez informés|$)", re.IGNORECASE | re.DOTALL)


def _texte_brut(valeur):
    """Texte d'une alerte sans balises HTML ni espaces multiples."""
    texte = html.unescape(re.sub(r"<[^>]+>", " ", str(valeur or "")))
    return re.sub(r"\s+", " ", texte).strip()


# Titre d'une alerte de suppression : « 3303 du 10/12 SUPPRIME ».
_TITRE_SUPPRESSION = re.compile(r"^\s*(\d{3,6}) du (\d{2}/\d{2})\b.*SUPPRIM", re.IGNORECASE)


def _causes_depuis_alertes(alertes):
    """{(numéro, "JJ/MM"): motif} tiré des alertes SNCF (alertes.csv) qui
    annoncent la suppression d'un train précis — titre « 3303 du 10/12
    SUPPRIME », description « … Motif : Incident lors de la préparation du
    train. Restez informés… ». Seul endroit où la SNCF publie encore la
    cause depuis la bascule NeTEx/SIRI du 2026-11-25 (Navitia ne la donne
    plus, voir navitia.py). Seul le TITRE désigne le train supprimé : la
    description cite aussi le train de report (« Report train n°850018 »),
    qui n'est pas annulé — vérifié le 2026-12-10. L'alerte la plus récente
    l'emporte."""
    causes = {}
    if alertes.empty:
        return causes
    for _, alerte in alertes.sort_values("poll_time").iterrows():
        titre = _TITRE_SUPPRESSION.match(_texte_brut(alerte.get("texte", "")))
        motif = _MOTIF_ALERTE.search(_texte_brut(alerte.get("description", "")))
        if titre and motif:
            causes[(titre.group(1), titre.group(2))] = motif.group(1).strip(" .")
    return causes


def charger_evenements(fichier=PERTURBATIONS_FILE, fichier_alertes=LOCAL_ALERTES):
    """Charge perturbations_detectees.csv pour l'affichage — même logique
    tolérante aux fichiers absents/corrompus que charger_alertes().

    Cause d'une annulation : celle de Navitia, enregistrée à la détection
    (navitia.py) ; si elle est vide, celle de l'alerte SNCF qui annonce ce
    train à cette date (_causes_depuis_alertes). Complétée à la lecture
    seulement — le fichier n'est pas réécrit (collect_realtime.py et
    collect_alertes.py tournent tous deux à l'heure pile). Si la SNCF
    republie un jour la cause dans Navitia, elle reprend la main seule."""
    try:
        evenements = pd.read_csv(fichier)
    except (FileNotFoundError, pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError):
        evenements = pd.DataFrame(columns=PERTURBATIONS_FIELDNAMES)
    evenements["poll_time"] = pd.to_datetime(evenements["poll_time"], utc=True, errors="coerce")
    # "cause" ajoutée après coup (voir migration nécessaire avant déploiement,
    # mémoire du projet) : absente d'un fichier pas encore migré, et une
    # cellule CSV vide devient NaN sous pandas (truthy-ambigu) plutôt que "".
    if "cause" not in evenements.columns:
        evenements["cause"] = ""
    evenements["cause"] = evenements["cause"].fillna("")
    vides = (evenements["type"] == "trajet_annule") & (evenements["cause"] == "")
    if vides.any():
        causes = _causes_depuis_alertes(charger_alertes(fichier_alertes))
        if causes:
            def cause_alerte(ligne):
                date = str(ligne["start_date"])
                cle = (format_numero_train(ligne["train"]), f"{date[6:8]}/{date[4:6]}")
                return causes.get(cle, "")
            evenements.loc[vides, "cause"] = evenements[vides].apply(cause_alerte, axis=1)
    return evenements
