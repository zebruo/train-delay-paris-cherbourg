"""Interroge le flux SNCF GTFS-RT des alertes (travaux, incidents,
perturbations...) et enregistre celles concernant une gare de la ligne
Paris-Cherbourg dans alertes.csv.

Contrairement à collect_realtime.py (retards, toutes les 5 min), une alerte
reste active plusieurs heures/jours d'affilée — inutile de la sonder aussi
souvent : à lancer toutes les 60 min via une tâche planifiée séparée.

Recoupement en deux temps (corrigé le 2026-12-07) :
- par gare (informed_entity.stop_id, format "StopArea:OCE<code>", résolu
  via gtfs/stops.txt) — seul critère jusqu'ici ;
- par NUMÉRO DE TRAIN (informed_entity.trip) : le flux désigne presque
  toujours les trains concernés plutôt que les gares (10 733 entités trip
  contre 156 stop_id sur un échantillon du 2026-12-07). Ses trip_id sont
  courts ("OCESN852636F", aussi "...R", "OCELO...", "OCEEA...") et ne
  correspondent pas tels quels à ceux du flux de retards, mais ils
  contiennent le numéro du train, comparé à ceux du référentiel. Sans ce
  second critère, AUCUNE alerte n'avait été retenue entre le 2026-08-13 et
  le 2026-12-07 (alertes.csv réduit à son en-tête), alors que le flux en
  contenait plusieurs par jour pour la ligne (heurts d'animaux, vitesse
  réduite, trains courts...).
"""
import csv
import os
import re
from datetime import datetime, timezone

import urllib.request
from google.transit import gtfs_realtime_pb2

FEED_URL = "https://proxy.transport.data.gouv.fr/resource/sncf-gtfs-rt-service-alerts"
ALERTES_FILE = "alertes.csv"
FIELDNAMES = ["id", "gares", "cause", "effet", "debut", "fin", "texte", "description", "poll_time"]

# Les 11 gares réellement sur la ligne (voir GARES_LIGNE dans viewer.py) —
# une alerte n'est retenue que si elle cite au moins une de ces gares.
GARES_LIGNE = {
    "Paris Saint-Lazare", "Mantes-la-Jolie", "Évreux Normandie", "Bernay",
    "Lisieux", "Caen", "Bayeux", "Lison", "Carentan", "Valognes", "Cherbourg",
}

# Numéro de train dans un trip_id SNCF, des deux flux : "OCESN852636F"
# (alertes) comme "OCESN852636F1187_F:TER:..." (référentiel).
MOTIF_NUMERO_TRAIN = re.compile(r"^OCE[A-Z]{2}(\d+)[A-Z]")

# Au-delà de ce nombre de trains de la ligne cités, une alerte est une
# information générale (ex : « Service annuel 2027 », 674 trains cités,
# active un mois entier) et non une perturbation : elle s'afficherait sinon
# dans chaque rapport de la période. Une vraie perturbation en cite au plus
# une douzaine (échantillon du 2026-12-07). Ne s'applique pas aux alertes
# retenues par gare.
MAX_TRAINS_CITES = 50

# Titres génériques sans contenu : la vraie information est alors dans la
# description (« Les conditions climatiques exceptionnelles imposent... »).
TITRES_GENERIQUES = ("plus d'information", "plus d'informations")


def build_stop_names():
    """Correspondance stop_id -> nom de gare, à partir du référentiel
    (StopPoint) complété par gtfs/stops.txt (StopArea, format utilisé par la
    plupart des alertes) — même logique que formatting.build_stop_names(),
    dupliquée ici plutôt qu'importée : ce script tourne sur le Pi, où
    formatting.py (dépendance de viewer.py uniquement) n'est pas déployé."""
    noms = {}
    with open("reference_paris_cherbourg.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            noms[row["stop_id"]] = row["stop_name"]
    try:
        with open("gtfs/stops.txt", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                noms.setdefault(row["stop_id"], row["stop_name"])
    except FileNotFoundError:
        pass  # gtfs/ n'est qu'un complément local optionnel, pas indispensable
    return noms


def numeros_trains_ligne():
    """Numéros des trains du référentiel (ceux de la ligne)."""
    numeros = set()
    with open("reference_paris_cherbourg.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            m = MOTIF_NUMERO_TRAIN.match(row["trip_id"])
            if m:
                numeros.add(m.group(1))
    return numeros


def libelle_trains(numeros):
    """« Train 851024 » / « Trains 3320, 3321, 852038 (+2) » : tient lieu de
    colonne « gares » pour une alerte retenue par numéro de train seulement
    (le rapport PDF et l'onglet Perturbations l'affichent tel quel)."""
    tries = sorted(numeros, key=int)
    if len(tries) == 1:
        return f"Train {tries[0]}"
    reste = f" (+{len(tries) - 3})" if len(tries) > 3 else ""
    return "Trains " + ", ".join(tries[:3]) + reste


def fetch_feed():
    feed = gtfs_realtime_pb2.FeedMessage()
    with urllib.request.urlopen(FEED_URL, timeout=30) as response:
        feed.ParseFromString(response.read())
    return feed


def texte_fr(champ_traduit):
    """Un TranslatedString GTFS-RT (header_text/description_text) contient
    une traduction par langue — on préfère le français, à défaut la première
    disponible plutôt que de laisser le champ vide."""
    for t in champ_traduit.translation:
        if t.language == "fr":
            return nettoyer_texte(t.text)
    return nettoyer_texte(champ_traduit.translation[0].text) if champ_traduit.translation else ""


def nettoyer_texte(texte):
    """Les description_text de ce flux contiennent parfois du HTML brut (ex:
    "<p>Guichets fermés...</p>") — rien dans l'appli ne rend du HTML, donc les
    balises seraient affichées telles quelles sans ce nettoyage."""
    sans_balises = re.sub(r"<[^>]+>", " ", texte)
    # Les textes SNCF laissent parfois une espace avant la ponctuation
    # (« Lisieux , Heurt d'un sanglier », « secteur de Lisieux . Nos
    # équipes », 2026-12-07) — retirée ici, une fois pour toutes (PDF et site).
    # Simple replace plutôt qu'une regex \s+([,.]) (retour arrière
    # quadratique, SonarQube S8786) : les espaces sont déjà réduites à une
    # seule par le join/split.
    return " ".join(sans_balises.split()).replace(" ,", ",").replace(" .", ".")


def formater_horodatage(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else ""


def alertes_pertinentes(feed, stop_names, trains_ligne):
    """Filtre les alertes du flux à celles citant au moins une gare OU un
    train de la ligne (voir le docstring du module), avec les gares
    concernées résolues en noms lisibles — ou, à défaut, les numéros des
    trains concernés."""
    for entity in feed.entity:
        if not entity.HasField("alert"):
            continue
        alert = entity.alert
        stop_ids = [ie.stop_id for ie in alert.informed_entity if ie.HasField("stop_id")]
        gares = sorted({stop_names[sid] for sid in stop_ids if sid in stop_names} & GARES_LIGNE)
        trains = {
            m.group(1)
            for ie in alert.informed_entity if ie.HasField("trip")
            for m in [MOTIF_NUMERO_TRAIN.match(ie.trip.trip_id)] if m
        } & trains_ligne
        if not gares and not (0 < len(trains) <= MAX_TRAINS_CITES):
            continue
        debut = alert.active_period[0].start if alert.active_period else None
        fin = alert.active_period[0].end if alert.active_period else None
        texte = texte_fr(alert.header_text)
        description = texte_fr(alert.description_text)
        if texte.rstrip(" :").lower() in TITRES_GENERIQUES and description:
            texte = description
        yield {
            "id": entity.id,
            "gares": ", ".join(gares) if gares else libelle_trains(trains),
            "cause": gtfs_realtime_pb2.Alert.Cause.Name(alert.cause),
            "effet": gtfs_realtime_pb2.Alert.Effect.Name(alert.effect),
            "debut": formater_horodatage(debut),
            "fin": formater_horodatage(fin),
            "texte": texte,
            "description": description,
        }


def main():
    stop_names = build_stop_names()
    feed = fetch_feed()
    poll_time = datetime.now(timezone.utc).isoformat()

    ids_connus = set()
    if os.path.isfile(ALERTES_FILE):
        with open(ALERTES_FILE, encoding="utf-8") as f:
            ids_connus = {row["id"] for row in csv.DictReader(f)}

    # Une alerte reste dans le flux national à chaque sondage tant qu'elle
    # est active — dédoublonnée par id plutôt que ré-écrite à chaque fois
    # (même logique d'accumulation append-only que observations.csv). Ne
    # capture donc que l'état de l'alerte au moment où elle est vue pour la
    # première fois : si son texte ou sa période changent ensuite, cette
    # mise à jour n'est pas répercutée (limite acceptée pour une v1).
    nouvelles = [a for a in alertes_pertinentes(feed, stop_names, numeros_trains_ligne())
                 if a["id"] not in ids_connus]
    for a in nouvelles:
        a["poll_time"] = poll_time

    file_exists = os.path.isfile(ALERTES_FILE)
    with open(ALERTES_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        writer.writerows(nouvelles)

    print(f"{poll_time} : {len(nouvelles)} nouvelle(s) alerte(s) pertinente(s) "
          f"(sur {len(feed.entity)} alertes dans le flux national).")


if __name__ == "__main__":
    main()
