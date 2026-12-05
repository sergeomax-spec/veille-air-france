"""Chargement de la configuration et des périodes de haute saison."""
from __future__ import annotations

import csv
import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

RACINE = Path(__file__).resolve().parent.parent
FICHIER_CONFIG = RACINE / "config.yaml"
FICHIER_HAUTE_SAISON = RACINE / "haute_saison.csv"
COLONNES_HAUTE_SAISON = [
    "libelle", "date_debut", "date_fin",
    "tarif_reference_eur", "seuil_alerte_eur", "notes",
]

PARITE_XAF = 655.957  # parité fixe EUR / FCFA (XAF et XOF)


@dataclass
class PeriodeHauteSaison:
    libelle: str
    debut: dt.date
    fin: dt.date
    tarif_reference_eur: float | None = None
    seuil_alerte_eur: float | None = None
    notes: str = ""

    def contient(self, jour: dt.date) -> bool:
        return self.debut <= jour <= self.fin


@dataclass
class Config:
    origine: str
    destination: str
    compagnie: str
    seuil_eur: float
    cabine: str
    adultes: int
    max_correspondances: int
    fournisseur: str
    paires: list[tuple[dt.date, dt.date]]
    taux_change: dict[str, float] = field(default_factory=dict)
    baisse_minimale_eur: float = 20
    rappel_apres_heures: float = 24
    alerte_panne_apres_echecs: int = 3
    historique_jours: int = 180
    requetes_paralleles: int = 4
    requetes_par_minute: int = 55
    famille_tarifaire: str = ""
    rapport_a_chaque_passage: bool = True
    lignes_rapport: int = 10


def _date(valeur) -> dt.date:
    if isinstance(valeur, dt.date):
        return valeur
    return dt.date.fromisoformat(str(valeur).strip())


def _nombre(valeur) -> float | None:
    if valeur is None:
        return None
    texte = str(valeur).strip().replace("\u202f", "").replace(" ", "").replace(",", ".")
    if not texte:
        return None
    return float(texte)


def construire_paires(recherches: dict, aujourdhui: dt.date, maximum: int) -> list[tuple[dt.date, dt.date]]:
    paires: set[tuple[dt.date, dt.date]] = set()
    for item in recherches.get("dates_fixes") or []:
        aller, retour = _date(item["aller"]), _date(item["retour"])
        if retour <= aller:
            raise ValueError(f"Date de retour {retour} avant l'aller {aller}")
        paires.add((aller, retour))

    fenetre = recherches.get("fenetre") or {}
    if fenetre.get("actif"):
        premier = int(fenetre.get("premier_depart_jours", 0))
        jours_max = int(fenetre.get("jours_max", 20))
        smin = max(1, int(fenetre.get("sejour_min_jours", 1)))
        smax = int(fenetre.get("sejour_max_jours", 10))
        for decalage in range(premier, jours_max + 1):
            aller = aujourdhui + dt.timedelta(days=decalage)
            for duree in range(smin, smax + 1):
                if decalage + duree <= jours_max:
                    paires.add((aller, aller + dt.timedelta(days=duree)))

    grille = recherches.get("grille") or {}
    if grille.get("actif"):
        debut = int(grille.get("premier_depart_jours", 14))
        fin = int(grille.get("dernier_depart_jours", 120))
        pas = max(1, int(grille.get("pas_jours", 7)))
        for decalage in range(debut, fin + 1, pas):
            aller = aujourdhui + dt.timedelta(days=decalage)
            for duree in grille.get("durees_sejour_jours") or [21]:
                paires.add((aller, aller + dt.timedelta(days=int(duree))))

    futures = sorted(p for p in paires if p[0] >= aujourdhui)
    return futures[:maximum]


def charger_config(chemin: Path = FICHIER_CONFIG, aujourdhui: dt.date | None = None) -> Config:
    brut = yaml.safe_load(chemin.read_text(encoding="utf-8"))
    aujourdhui = aujourdhui or dt.datetime.now(ZoneInfo("Europe/Paris")).date()  # jour de la demande, heure de Paris
    alertes = brut.get("alertes") or {}
    return Config(
        origine=brut["route"]["origine"].upper(),
        destination=brut["route"]["destination"].upper(),
        compagnie=str(brut.get("compagnie", "AF")).upper(),
        seuil_eur=float(brut.get("seuil_eur", 1400)),
        cabine=brut.get("cabine", "economy"),
        adultes=int(brut.get("passagers_adultes", 1)),
        max_correspondances=int(brut.get("max_correspondances", 1)),
        fournisseur=str(brut.get("fournisseur", "duffel")).lower(),
        paires=construire_paires(
            brut.get("recherches") or {}, aujourdhui,
            int(brut.get("max_recherches_par_execution", 25)),
        ),
        taux_change={k.upper(): float(v) for k, v in (brut.get("taux_change") or {}).items()},
        baisse_minimale_eur=float(alertes.get("baisse_minimale_eur", 20)),
        rappel_apres_heures=float(alertes.get("rappel_apres_heures", 24)),
        alerte_panne_apres_echecs=int(alertes.get("alerte_panne_apres_echecs", 3)),
        historique_jours=int(brut.get("historique_jours", 180)),
        requetes_paralleles=max(1, int(brut.get("requetes_paralleles", 4))),
        requetes_par_minute=max(1, int(brut.get("requetes_par_minute", 55))),
        famille_tarifaire=str(brut.get("famille_tarifaire") or "").strip(),
        rapport_a_chaque_passage=bool(alertes.get("rapport_a_chaque_passage", True)),
        lignes_rapport=max(1, int(alertes.get("lignes_rapport", 10))),
    )


def charger_haute_saison(chemin: Path = FICHIER_HAUTE_SAISON) -> list[PeriodeHauteSaison]:
    if not chemin.exists():
        return []
    periodes = []
    with chemin.open(encoding="utf-8-sig", newline="") as f:
        for n, ligne in enumerate(csv.DictReader(f), start=2):
            libelle = (ligne.get("libelle") or "").strip()
            if not libelle or libelle.startswith("#"):
                continue
            try:
                periode = PeriodeHauteSaison(
                    libelle=libelle,
                    debut=_date(ligne["date_debut"]),
                    fin=_date(ligne["date_fin"]),
                    tarif_reference_eur=_nombre(ligne.get("tarif_reference_eur")),
                    seuil_alerte_eur=_nombre(ligne.get("seuil_alerte_eur")),
                    notes=(ligne.get("notes") or "").strip(),
                )
            except (KeyError, ValueError) as e:
                raise ValueError(f"haute_saison.csv ligne {n} invalide : {e}") from e
            if periode.fin < periode.debut:
                raise ValueError(f"haute_saison.csv ligne {n} : date_fin avant date_debut")
            periodes.append(periode)
    return periodes


def enregistrer_haute_saison(periodes: list[PeriodeHauteSaison], chemin: Path = FICHIER_HAUTE_SAISON) -> None:
    def fmt(x):
        return "" if x is None else (f"{x:.0f}" if float(x).is_integer() else f"{x:.2f}")

    with chemin.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLONNES_HAUTE_SAISON)
        for p in sorted(periodes, key=lambda p: p.debut):
            w.writerow([p.libelle, p.debut.isoformat(), p.fin.isoformat(),
                        fmt(p.tarif_reference_eur), fmt(p.seuil_alerte_eur), p.notes])


def periode_pour(aller: dt.date, retour: dt.date, periodes: list[PeriodeHauteSaison]) -> PeriodeHauteSaison | None:
    """Période de haute saison qui couvre le voyage (priorité à la date d'aller)."""
    for jour in (aller, retour):
        for p in periodes:
            if p.contient(jour):
                return p
    return None


def seuil_pour(aller: dt.date, retour: dt.date, periodes: list[PeriodeHauteSaison],
               defaut: float) -> tuple[float, PeriodeHauteSaison | None]:
    periode = periode_pour(aller, retour, periodes)
    if periode and periode.seuil_alerte_eur is not None:
        return periode.seuil_alerte_eur, periode
    return defaut, periode


def vers_eur(montant: float, devise: str, taux: dict[str, float]) -> float:
    devise = devise.upper()
    if devise == "EUR":
        return round(montant, 2)
    if devise in ("XAF", "XOF"):
        return round(montant / PARITE_XAF, 2)
    if devise in taux:
        return round(montant / taux[devise], 2)
    raise ValueError(f"Devise {devise} sans taux de change dans config.yaml")
