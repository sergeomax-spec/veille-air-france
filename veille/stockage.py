"""État des alertes (anti-doublons) et historique des prix."""
from __future__ import annotations

import csv
import datetime as dt
import json
from pathlib import Path

from .config import RACINE

DOSSIER = RACINE / "data"
FICHIER_ETAT = DOSSIER / "etat.json"
FICHIER_HISTORIQUE = DOSSIER / "historique.csv"
COLONNES_HISTO = ["horodatage", "aller", "retour", "prix_eur", "prix_origine", "devise",
                  "vols", "seuil_eur", "sous_seuil", "periode_haute_saison", "source"]


def charger_etat(chemin: Path = FICHIER_ETAT) -> dict:
    if chemin.exists():
        return json.loads(chemin.read_text(encoding="utf-8"))
    return {"alertes": {}, "echecs_consecutifs": 0}


def enregistrer_etat(etat: dict, chemin: Path = FICHIER_ETAT) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(etat, indent=2, ensure_ascii=False), encoding="utf-8")


def doit_alerter(precedente: dict | None, prix: float, maintenant: dt.datetime,
                 baisse_min: float, rappel_heures: float) -> bool:
    """Première alerte, nouvelle baisse significative, ou rappel après un délai."""
    if not precedente:
        return True
    if prix <= float(precedente["prix_eur"]) - baisse_min:
        return True
    derniere = dt.datetime.fromisoformat(precedente["horodatage"])
    return (maintenant - derniere) >= dt.timedelta(hours=rappel_heures)


def ajouter_historique(lignes: list[dict], conservation_jours: int,
                       chemin: Path = FICHIER_HISTORIQUE, maintenant: dt.datetime | None = None) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    existantes = lire_historique(chemin)
    limite = (maintenant or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=conservation_jours)
    gardees = [l for l in existantes if dt.datetime.fromisoformat(l["horodatage"]) >= limite]
    with chemin.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLONNES_HISTO)
        w.writeheader()
        w.writerows(gardees + lignes)


def lire_historique(chemin: Path = FICHIER_HISTORIQUE) -> list[dict]:
    if not chemin.exists():
        return []
    with chemin.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))
