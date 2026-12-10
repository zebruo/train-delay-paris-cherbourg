# train-delay-paris-cherbourg

Suivi en temps réel des retards sur la ligne SNCF Paris ↔ Cherbourg : collecte
GTFS-RT sur une VPS, interface web (FastAPI + htmx, en ligne sur
[paris-cherbourg.generalbol.fr](https://paris-cherbourg.generalbol.fr), avec
une section dédiée mobile) et desktop (Tkinter), rapports PDF automatiques et
détection des perturbations.

## Architecture

Migration d'un Raspberry Pi vers une VPS (IONOS) terminée : la VPS est la
seule source de collecte depuis le 2026-08-14. Le Pi reste allumé, mais
change de rôle — il ne collecte plus rien lui-même, il sert uniquement de
relais vers le NAS (rapports PDF et sauvegarde d'`observations.db`, voir
plus bas), parce qu'il est sur le même réseau local que le NAS,
contrairement à la VPS (serveur public).

- **VPS** — collecte en continu et héberge l'appli web en production. Cron :
  - `collect_realtime.py` (toutes les 5 min) : interroge le flux GTFS-RT SNCF, enrichit chaque relevé avec la météo réelle de la gare (Météo-France, réseau RADOME/ETENDU — repli automatique sur Open-Meteo en cas d'échec/absence de clé) et écrit dans `observations.db` (SQLite, écritures atomiques, colonnes typées). Détecte aussi les annulations/arrêts supprimés (`perturbations.py`, écrit `perturbations_detectees.csv`) — pour chaque annulation réellement nouvelle, récupère sa cause via l'API SNCF (Navitia, `navitia.py`, voir `SNCF_API_TOKEN` plus bas).
  - `collect_alertes.py` (toutes les heures) : perturbations/travaux signalés, écrit `alertes.csv`.
  - `verifier_gtfs.py` (03:15) : compare le référentiel local aux horaires théoriques publiés par la SNCF, détecte quand `reference_paris_cherbourg.csv` devient obsolète. Envoie aussi un SMS (une fois par épisode) quand les 5 dernières annulations sont sans cause : source Navitia ou format des alertes SNCF probablement changé.
  - `rafraichir_caches_historique.py` (toutes les ~15 min) : précalcule les résultats les plus coûteux, chacun dans une table dédiée d'`observations.db`, pour éviter de rescanner toute la base à chaque requête :
    - les onglets Graphique (« tout l'historique ») et Par jour/heure, pour la combinaison de filtres par défaut ;
    - les Rapports hebdomadaire et mensuel ;
    - la barre de stats globale.
    - les mois clos de l'onglet Bilan, calculés une seule fois puis figés.
  - `app_fastapi.py` tourne en continu (`systemd`, `train-delay.service`) derrière nginx + HTTPS (Let's Encrypt), lit directement `observations.db` — pas de rapatriement réseau, la collecte et l'appli sont sur la même machine.
- **Raspberry Pi** — ne collecte plus (`collect_realtime.py`/`collect_alertes.py` retirés de son cron, plus présents du tout sur le Pi depuis le nettoyage du 2026-08-16) ; reste allumé uniquement comme relais vers le NAS (même IP privée que lui, contrairement à la VPS, serveur public). Deux Raspberry Pi, un seul actif à la fois (l'autre garde les mêmes lignes commentées dans son crontab, prêt à reprendre le relais) :
  - **Pi 4** (`PI4_HOST`) — source active de production depuis le 2026-09-07 : `executer_rapport_pi.sh` quotidien (03:30), hebdomadaire (03:35 le lundi), mensuel (03:40 le 1er du mois), `sauvegarder_observations_nas.sh` (03:45). Bascule décidée après un blocage du Pi 2 le 2026-09-04 (`rsync observations.db` resté figé, insensible à `kill -9`, résolu seulement par un redémarrage complet) — le Pi 4 (3,7 Go de RAM, contre ~942 Mo au Pi 2) prenait déjà seul le rapport mensuel en charge depuis le 2026-09-01 pour la même raison de RAM.
  - **Pi 2** (`PI2_HOST`) — en secours, cron commenté ; le réactiver nécessite de d'abord commenter les mêmes lignes côté Pi 4, pour éviter une double génération/numérotation (compteurs de `rapports/.compteur.json` synchronisés entre les deux à chaque bascule).
  - `executer_rapport_pi.sh` rapatrie d'abord `observations.db`/`alertes.csv` depuis la VPS par rsync, génère le rapport (`generer_rapport.py`), puis l'envoie au NAS (`envoyer_rapport_nas_pi.sh`) et pousse une copie à nom fixe (toujours écrasée, pas d'historique) vers la VPS (`envoyer_rapport_vps_pi.sh`) pour le bouton de téléchargement de l'onglet "Rapports" — seule exception au sens de circulation habituel (VPS -> Pi), la VPS ne pouvant pas atteindre le Pi/NAS elle-même. Ne garde localement que les 10 PDF les plus récents par période (le NAS et la VPS conservent chacun leur propre copie complète).
  - `sauvegarder_observations_nas.sh` (quotidien 03:45, indépendant de la génération de rapport) : sauvegarde datée d'`observations.db` (rapatrié depuis la VPS) vers le NAS, ne garde que les 3 sauvegardes les plus récentes.
- **PC** — `viewer.py` (Tkinter, **plus maintenu depuis le 2026-12-04** : conservé tel quel, sans corrections ni nouvelles fonctionnalités) : rapatrie `observations.db` depuis la VPS par rsync (bouton "Rafraîchir depuis la VPS"), même fonctionnalités que l'appli web plus l'onglet "Guide statistiques" et les actions qui écrivent sur la VPS (boutons de l'onglet "Vérification GTFS"). `app_fastapi.py` peut aussi tourner en local sur le PC (utile pour tester une modification avant de la déployer, ou en secours hors-ligne) — il lit alors la copie locale d'`observations.db`, elle aussi rapatriée par `viewer.py`, sans se rafraîchir tout seul.
  - `vps_control.py` (PC) — met le projet en sommeil ou le réveille (site, crons de la VPS et du Pi 4, page « Ce site n'est plus maintenu »), de façon réversible.
- **NAS** — destination des rapports PDF, et depuis le 2026-08-15 d'une sauvegarde quotidienne d'`observations.db` (voir `sauvegarder_observations_nas.sh` ci-dessus, 3 sauvegardes les plus récentes conservées). L'ancien historique CSV collecté par le Pi jusqu'au 2026-08-14 (`observations.csv`/`alertes.csv`/`backups/`) reste archivé séparément, figé à cette date (`backup_local.sh`/`backup_to_nas.sh`, retirés du cron, supprimés depuis).

## Fonctionnalités

Communes aux deux interfaces :

- **Circulations** (anciennement "Tableau") — dernier relevé par gare/train, code couleur (rouge/orange/doré) selon le retard à l'arrivée et au départ.
- **Graphique / Par jour-heure** — vue d'ensemble des retards sur la période.
- **Suivi d'un train** — évolution du retard relevé par relevé pour une circulation donnée.
- **Perturbations** — alertes SNCF officielles et trajets annulés/arrêts supprimés détectés en temps réel.
- **Vérification GTFS** — écart entre le référentiel utilisé par l'appli et les horaires SNCF actuellement publiés (disparus/modifiés/nouveaux/renommés).
- **Quizz** (hors section mobile) — questions à choix multiples sur la bonne lecture des statistiques affichées (contenu statique dérivé du guide statistiques, `static/quizz.js`, 20 questions) ; un index permet de sauter directement à une question précise sans perdre la progression de la partie en cours.

Propre à `viewer.py` (plus maintenu depuis le 2026-12-04) :

- **Guide statistiques** — explication de chaque statistique et code couleur (contenu de `generer_guide_statistiques.py`, qui peut aussi produire `guide_statistiques.pdf`) — figé avec `viewer.py`, l'aide du site (`templates/_dialogue_aide.html`) fait référence.
- Boutons "Lancer la vérification maintenant", "Régénérer" et "Déployer vers la VPS" sur l'onglet "Vérification GTFS" — absents de la version web, qui reste volontairement en lecture seule tant qu'il n'y a pas d'authentification. "Déployer vers la VPS" envoie le référentiel régénéré (+ `gtfs/stops.txt`) et redémarre le service à distance pour qu'il en tienne compte immédiatement.

Propre à l'appli web :

- **Rapports** — même contenu que les rapports PDF ci-dessous (quotidien/hebdomadaire/mensuel : stats, météo, Top 5 des circulations les plus perturbées ou graphiques mensuels selon la période), recalculé en direct en SQL plutôt que généré à l'avance. Le périmètre est fixe (11 gares de la ligne, comme le PDF), sans filtre Gare/Train/Sens. Un bouton télécharge le vrai PDF de la période affichée (dernière version poussée par le Pi, voir plus haut). Cartes avec détail dépliable :
  - « Circulations perturbées » et « Retard cumulé » : quotidien/hebdomadaire seulement, jamais mensuel ;
  - « Circulations annulées » : comptées en circulations (train + date) ;
  - « Perturbations » : alertes SNCF actives à un moment de la période ;
  - « Arrivées non confirmées » : trains sortis du flux temps réel avant leur arrivée au terminus, exclus de tous les autres chiffres ; tolérance de 5 min avant l'arrivée prévue.

  Ces trois dernières cartes ont aussi une ligne dans le PDF.
- **Bilan** — frise des 11 gares de la ligne : pour chaque gare et chaque sens, part des passages avec plus de 5 min de retard sur tous les mois clos (vert ≤ 5 %, orange ≤ 10 %, rouge au-delà), avec le détail mois par mois de la gare choisie et les gares qui se dégradent le dernier mois. En dessous, section « Par liaison » : note de 1 à 5 étoiles par liaison (origine → terminus), d'après la part des trains arrivés avec plus de 5 min de retard à la dernière gare de la ligne desservie (★★★★★ ≤ 5 %, ★★★★ ≤ 8 %, ★★★ ≤ 15 %, ★★ ≤ 20 %), en deux colonnes vers Cherbourg / vers Paris (liaisons de moins de 50 trains écartées). Chaque mois est figé à sa clôture dans les tables `bilan_gares_mensuel` et `bilan_liaisons_mensuel` d'`observations.db`, avec le filtre « arrivée confirmée » à partir de décembre 2026 (août-novembre calculés après coup sans ce filtre).
- **Aide « Comment lire les statistiques »** — fenêtre ouverte depuis l'en-tête (`templates/_dialogue_aide.html`) : ce que veut dire chaque chiffre, avec un exemple, pour l'appli comme pour les rapports.

Propre à la section mobile (`/mobile`) :

- **Mon train** — résout gare de départ + gare d'arrivée + jour de la semaine + heure théorique en train (jusqu'à 3 candidats proposés en cas d'ambiguïté), affiche sa carte de stats (% à l'heure, retard moyen/max, historique des 90 derniers jours) à la gare choisie — bascule possible entre départ et arrivée sans relancer une recherche.
- **Tendances** — part des passages avec plus de 5 min de retard à une gare donnée, par heure de passage prévue ou par jour de la semaine, sur tout l'historique, avec meilleur créneau / créneau le plus perturbé. Même mesure, mêmes couleurs et même légende que l'onglet Bilan.
- **Bilan** — version mobile de l'onglet Bilan (mêmes mois figés, `calculer_contexte_bilan`) : étoiles par liaison avec bascule Vers Cherbourg / Vers Paris (toucher une liaison affiche le nombre de trains), puis la frise des gares en tableau (une pastille par sens), sans le détail mois par mois.
- **Alertes** — travaux/perturbations actives et annulations récentes.
- **Favoris** — trajets (gare/heure/train) enregistrés en local (`localStorage`, pas de compte utilisateur), stats rafraîchies à chaque ouverture de l'onglet.

Interface volontairement séparée du desktop plutôt qu'une adaptation
responsive de l'existant (templates/CSS propres, `static/mobile.css` /
`static/mobile.js`) : cartes empilées, barres CSS pures (pas de Plotly),
thème sombre par défaut.

Les rapports PDF (`generer_rapport.py`, envoyés au NAS via le Pi) et le
référentiel des trajets (`build_reference.py`, à partir de l'export GTFS
statique national SNCF) tournent indépendamment des deux interfaces.
L'onglet "Rapports" ci-dessus reproduit le même contenu en direct, mais
reste une implémentation SQL séparée (pas de lecture du PDF) — période et
libellés partagés avec `generer_rapport.py` via `formatting.py`
(`calculer_periode`, `texte_periode_rapport`) pour ne pas diverger.

## Installation

```bash
git clone git@github.com:zebruo/train-delay-paris-cherbourg.git
cd train-delay-paris-cherbourg
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt        # PC (interface complète)
# ou : pip install -r requirements-pi.txt   # Pi (rapports PDF, sans Tkinter/GUI)
```

### Configuration

Deux fichiers de configuration locale, non versionnés (contiennent des IP
privées) — à créer à partir des modèles fournis :

```bash
cp config.example.py config.py
cp config.sh.example config.sh
```

Puis renseigner `PI2_HOST`, `PI4_HOST`, `VPS_HOST`, `NAS_HOST`,
`CHEMIN_DISTANT_PI` et `CHEMIN_DISTANT_VPS` dans `config.py` (voir
Architecture ci-dessus pour le rôle actuel de chaque Pi — `PI4_HOST` est la
source active de production, `PI2_HOST` optionnel si un seul Pi suffit),
et `NAS_HOST`/`NAS_PORT`/`SSH_KEY_NAS`/
`VPS_HOST`/`SSH_KEY_VPS` dans `config.sh` (utilisé par les scripts bash
tournant sur le Pi, notamment `executer_rapport_pi.sh`), avec tes propres
valeurs. `NAS_PORT` : port SSH du NAS s'il a été changé du défaut (22) —
nécessite aussi `--rsync-path=/usr/bin/rsync` sur les appels `rsync` vers
le NAS (déjà en place dans `sauvegarder_observations_nas.sh`/
`envoyer_rapport_nas_pi.sh`) si le NAS est un Synology avec `rsync` setuid,
sans quoi le transfert échoue silencieusement avec "Permission denied"
malgré une authentification SSH réussie. `FREE_MOBILE_USER`/`FREE_MOBILE_PASS` dans `config.py` sont
optionnels — uniquement sur la VPS, pour l'alerte SMS de `verifier_gtfs.py`
quand « Nouveaux » reste > 0 plusieurs jours de suite (identifiants dans
l'Espace Abonné Free -> Notifications par SMS), et pour celle de
`collect_realtime.py` quand Météo-France ne répond plus depuis 48h.
`METEOFRANCE_API_KEY` dans `config.py` est optionnel — uniquement sur la
VPS, pour la météo réelle par station (sans elle, `collect_realtime.py`
utilise directement Open-Meteo) : clé gratuite sur
portail-api.meteofrance.fr, souscrire à l'API "Données d'observation" puis
générer un token de type "API Key". `SNCF_API_TOKEN` dans `config.py` est
optionnel — uniquement sur la VPS, pour récupérer la cause SNCF (API
Navitia) d'un trajet annulé, affichée dans "Perturbations" (mobile) ; sans
lui, les annulations restent affichées mais sans cause. Depuis le 25/11/2026,
la SNCF ne publie plus de texte de cause dans Navitia (nouvelle source
`realtime.sncf.siri-et-xml-piv`, vérifié le 10/12/2026 sur 500 perturbations) :
la cause est alors reprise du "Motif" de l'alerte SNCF (`alertes.csv`) dont le
titre annonce la suppression de ce train à cette date (complétée à la lecture
par `perturbations.charger_evenements`, le CSV n'est pas réécrit) ; le train
est cherché par `vehicle_journey.name` (le `headsign` contient désormais la
destination). Compte développeur
gratuit sur numerique.sncf.com/startup/api (150 000 requêtes/mois).

### Référentiel initial

`reference_paris_cherbourg.csv` n'est pas versionné (régénérable). Première
génération :

```bash
python3 build_reference.py
```

## Utilisation

```bash
uvicorn app_fastapi:app        # interface web (VPS en production ; ou PC, en local/test) — http://127.0.0.1:8000
python3 viewer.py              # interface desktop Tkinter (PC) — plus maintenue
python3 collect_realtime.py    # collecte (VPS, cron) — écrit observations.db (SQLite)
python3 generer_rapport.py quotidien|hebdomadaire|mensuel
```
