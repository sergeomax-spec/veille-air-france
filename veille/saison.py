"""Gestion des tarifs haute saison (utilisé par le formulaire GitHub Actions).

    python -m veille.saison ajouter --libelle "Été 2027" --debut 2027-07-01 --fin 2027-08-31 \
                                   --tarif 1650 --seuil 1500 --notes "vacances scolaires"
    python -m veille.saison supprimer --libelle "Été 2027"
    python -m veille.saison lister
"""
from __future__ import annotations

import argparse
import sys

from .config import PeriodeHauteSaison, _date, _nombre, charger_haute_saison, enregistrer_haute_saison


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    sous = p.add_subparsers(dest="action", required=True)
    a = sous.add_parser("ajouter")
    a.add_argument("--libelle", required=True)
    a.add_argument("--debut", required=True)
    a.add_argument("--fin", required=True)
    a.add_argument("--tarif", default="")
    a.add_argument("--seuil", default="")
    a.add_argument("--notes", default="")
    s = sous.add_parser("supprimer")
    s.add_argument("--libelle", required=True)
    sous.add_parser("lister")
    args = p.parse_args(argv)

    periodes = charger_haute_saison()
    if args.action == "lister":
        for x in periodes:
            print(f"{x.libelle} : {x.debut} → {x.fin} | réf {x.tarif_reference_eur} | seuil {x.seuil_alerte_eur}")
        return 0

    libelle = args.libelle.strip().replace(",", " ")
    if args.action == "supprimer":
        restantes = [x for x in periodes if x.libelle.lower() != libelle.lower()]
        if len(restantes) == len(periodes):
            print(f"Aucune période nommée « {libelle} »")
            return 1
        enregistrer_haute_saison(restantes)
        print(f"Période « {libelle} » supprimée")
        return 0

    try:
        nouvelle = PeriodeHauteSaison(
            libelle=libelle, debut=_date(args.debut), fin=_date(args.fin),
            tarif_reference_eur=_nombre(args.tarif), seuil_alerte_eur=_nombre(args.seuil),
            notes=args.notes.strip().replace(",", " "),
        )
    except ValueError as e:
        print(f"Valeur invalide : {e} (dates au format AAAA-MM-JJ, montants en euros)")
        return 1
    if nouvelle.fin < nouvelle.debut:
        print("La date de fin est avant la date de début")
        return 1
    periodes = [x for x in periodes if x.libelle.lower() != libelle.lower()] + [nouvelle]
    enregistrer_haute_saison(periodes)
    print(f"Période « {libelle} » enregistrée ({nouvelle.debut} → {nouvelle.fin})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
