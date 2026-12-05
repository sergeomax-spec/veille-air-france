"""Passage horaire : interroge la source, enregistre, alerte, met à jour le tableau de bord.

Usage :
    python -m veille.main               # source définie dans config.yaml
    python -m veille.main --simulation  # données fictives, pour tester sans clé API
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import os
import sys
import time
from dataclasses import dataclass
from zoneinfo import ZoneInfo

import requests

from . import notifications, stockage
from .config import RACINE, Config, PeriodeHauteSaison, charger_config, charger_haute_saison, seuil_pour
from .offres import Offre, lien_reservation
from .sources import SOURCES, ErreurSource

PARIS = ZoneInfo("Europe/Paris")
FICHIER_TABLEAU = RACINE / "TABLEAU_DE_BORD.md"


@dataclass
class Resultat:
    aller: dt.date
    retour: dt.date
    seuil: float
    periode: PeriodeHauteSaison | None
    meilleure: Offre | None
    erreur: str | None = None

    @property
    def cle(self) -> str:
        return f"{self.aller.isoformat()}_{self.retour.isoformat()}"

    @property
    def sous_seuil(self) -> bool:
        return self.meilleure is not None and self.meilleure.prix_eur < self.seuil


def euros(x: float | None) -> str:
    if x is None:
        return "—"
    return f"{x:,.0f} €".replace(",", " ")


def jour(d: dt.date) -> str:
    return d.strftime("%d/%m/%Y")


def interroger(cfg: Config, periodes, source: str) -> list[Resultat]:
    rechercher = SOURCES[source]
    session = requests.Session()
    resultats = []
    for aller, retour in cfg.paires:
        seuil, periode = seuil_pour(aller, retour, periodes, cfg.seuil_eur)
        try:
            offres = [o for o in rechercher(cfg, aller, retour, session) if o.uniquement_compagnie]
            meilleure = min(offres, key=lambda o: o.prix_eur) if offres else None
            resultats.append(Resultat(aller, retour, seuil, periode, meilleure))
            print(f"{jour(aller)} → {jour(retour)} : "
                  f"{euros(meilleure.prix_eur) if meilleure else 'aucune offre AF'} (seuil {euros(seuil)})")
        except (ErreurSource, requests.RequestException, ValueError) as e:
            resultats.append(Resultat(aller, retour, seuil, periode, None, erreur=str(e)))
            print(f"{jour(aller)} → {jour(retour)} : ERREUR {e}")
        if source != "simulation":
            time.sleep(1.5)
    return resultats


def message_alerte(cfg: Config, a_signaler: list[Resultat]) -> tuple[str, str]:
    meilleur = min(r.meilleure.prix_eur for r in a_signaler)
    sujet = f"✈️ Air France {cfg.origine}⇄{cfg.destination} dès {euros(meilleur)}"
    blocs = [f"<b>✈️ Air France {cfg.origine} ⇄ {cfg.destination} — tarif sous le seuil</b>"]
    for r in sorted(a_signaler, key=lambda r: r.meilleure.prix_eur):
        o = r.meilleure
        bloc = (f"\n<b>{jour(r.aller)} → {jour(r.retour)} : {euros(o.prix_eur)}</b> "
                f"(seuil {euros(r.seuil)})\n{html.escape(o.resume())}")
        if o.devise != "EUR":
            bloc += f"\nPrix source : {o.prix_origine:,.0f} {o.devise}".replace(",", " ")
        if r.periode:
            bloc += f"\n🔥 Haute saison « {html.escape(r.periode.libelle)} »"
            if r.periode.tarif_reference_eur:
                ecart = o.prix_eur - r.periode.tarif_reference_eur
                bloc += f" — réf. {euros(r.periode.tarif_reference_eur)} ({'+' if ecart >= 0 else '−'}{euros(abs(ecart))})"
        bloc += f'\n<a href="{lien_reservation(cfg.origine, cfg.destination, r.aller, r.retour)}">Voir / réserver</a>'
        blocs.append(bloc)
    return sujet, "\n".join(blocs)


def ecrire_tableau(cfg: Config, resultats: list[Resultat], periodes, source: str,
                   maintenant: dt.datetime) -> str:
    histo = stockage.lire_historique()
    plus_bas: dict[str, float] = {}
    for l in histo:
        if l.get("prix_eur"):
            cle = f"{l['aller']}_{l['retour']}"
            plus_bas[cle] = min(plus_bas.get(cle, float("inf")), float(l["prix_eur"]))

    lignes = [
        f"# ✈️ Veille Air France {cfg.origine} ⇄ {cfg.destination} (aller-retour)",
        "",
        f"**Dernier passage :** {maintenant.astimezone(PARIS):%d/%m/%Y à %H:%M} (heure de Paris) · "
        f"**Source :** {source} · **Seuil par défaut :** {euros(cfg.seuil_eur)} · "
        f"{cfg.adultes} adulte(s), {cfg.cabine}, ≤ {cfg.max_correspondances} correspondance(s)",
        "",
    ]
    sous = [r for r in resultats if r.sous_seuil]
    lignes.append(f"### 🟢 {len(sous)} date(s) sous le seuil" if sous else "### Aucune date sous le seuil pour l'instant")
    lignes += ["", "| Aller (NSI) | Retour (CDG) | Meilleur prix AF | Seuil | Plus bas vu | Vols | Haute saison |",
               "|---|---|---:|---:|---:|---|---|"]
    for r in sorted(resultats, key=lambda r: (r.meilleure is None, r.meilleure.prix_eur if r.meilleure else 0)):
        if r.erreur:
            prix, vols = "⚠️ erreur", html.escape(r.erreur[:60])
        elif r.meilleure:
            prix = ("🟢 **" + euros(r.meilleure.prix_eur) + "**") if r.sous_seuil else euros(r.meilleure.prix_eur)
            vols = " + ".join(r.meilleure.vols_aller) + " / " + (" + ".join(r.meilleure.vols_retour) or "—")
        else:
            prix, vols = "aucune offre AF", "—"
        saison = r.periode.libelle if r.periode else ""
        lignes.append(f"| {jour(r.aller)} | {jour(r.retour)} | {prix} | {euros(r.seuil)} | "
                      f"{euros(plus_bas.get(r.cle))} | {vols} | {saison} |")

    lignes += ["", "## 🔥 Tarifs haute saison saisis", ""]
    if periodes:
        lignes += ["| Période | Du | Au | Tarif de référence | Seuil d'alerte | Notes |", "|---|---|---|---:|---:|---|"]
        for p in sorted(periodes, key=lambda p: p.debut):
            lignes.append(f"| {p.libelle} | {jour(p.debut)} | {jour(p.fin)} | {euros(p.tarif_reference_eur)} | "
                          f"{euros(p.seuil_alerte_eur) if p.seuil_alerte_eur else 'défaut (' + euros(cfg.seuil_eur) + ')'} | {p.notes} |")
    else:
        lignes.append("_Aucune période saisie._")
    lignes += ["",
               "➕ Ajouter une période : onglet **Actions** → **Ajouter / supprimer un tarif haute saison** → **Run workflow**, "
               "ou modifier directement [`haute_saison.csv`](haute_saison.csv).",
               "", "_Fichier généré automatiquement à chaque passage — ne pas modifier à la main._", ""]
    texte = "\n".join(lignes)
    FICHIER_TABLEAU.write_text(texte, encoding="utf-8")
    return texte


def executer(source_forcee: str | None = None) -> int:
    cfg = charger_config()
    periodes = charger_haute_saison()
    source = source_forcee or cfg.fournisseur
    if source not in SOURCES:
        print(f"Source inconnue : {source} (choix : {', '.join(SOURCES)})")
        return 2
    maintenant = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    print(f"Veille {cfg.origine}⇄{cfg.destination} — {len(cfg.paires)} couple(s) de dates — source {source}")

    resultats = interroger(cfg, periodes, source)
    etat = stockage.charger_etat()

    # Historique
    stockage.ajouter_historique([{
        "horodatage": maintenant.isoformat(), "aller": r.aller.isoformat(), "retour": r.retour.isoformat(),
        "prix_eur": r.meilleure.prix_eur, "prix_origine": r.meilleure.prix_origine,
        "devise": r.meilleure.devise,
        "vols": " + ".join(r.meilleure.vols_aller) + " / " + " + ".join(r.meilleure.vols_retour),
        "seuil_eur": r.seuil, "sous_seuil": int(r.sous_seuil),
        "periode_haute_saison": r.periode.libelle if r.periode else "", "source": source,
    } for r in resultats if r.meilleure], cfg.historique_jours, maintenant=maintenant)

    # Alertes (anti-doublons)
    a_signaler = []
    for r in resultats:
        if r.sous_seuil and stockage.doit_alerter(etat["alertes"].get(r.cle), r.meilleure.prix_eur, maintenant,
                                                  cfg.baisse_minimale_eur, cfg.rappel_apres_heures):
            a_signaler.append(r)
        elif r.meilleure and not r.sous_seuil:
            etat["alertes"].pop(r.cle, None)  # repassé au-dessus : la prochaine baisse sera signalée
    if a_signaler:
        sujet, corps = message_alerte(cfg, a_signaler)
        canaux = notifications.envoyer(sujet, corps)
        print(f"Alerte envoyée ({', '.join(canaux) or 'aucun canal'}) pour {len(a_signaler)} date(s)")
        if canaux or source == "simulation":
            for r in a_signaler:
                etat["alertes"][r.cle] = {"prix_eur": r.meilleure.prix_eur, "horodatage": maintenant.isoformat()}
    cles_actives = {r.cle for r in resultats}
    etat["alertes"] = {k: v for k, v in etat["alertes"].items() if k in cles_actives}

    # Surveillance de panne
    if resultats and all(r.erreur for r in resultats):
        etat["echecs_consecutifs"] = etat.get("echecs_consecutifs", 0) + 1
        if etat["echecs_consecutifs"] == cfg.alerte_panne_apres_echecs:
            notifications.envoyer("⚠️ Veille Air France en panne",
                                  f"⚠️ <b>Veille Air France</b> : {etat['echecs_consecutifs']} passages de suite en échec.\n"
                                  f"Dernière erreur : {html.escape(resultats[0].erreur or '')}")
    else:
        etat["echecs_consecutifs"] = 0
    etat["dernier_passage"] = maintenant.isoformat()
    stockage.enregistrer_etat(etat)

    tableau = ecrire_tableau(cfg, resultats, periodes, source, maintenant)
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume:
        with open(resume, "a", encoding="utf-8") as f:
            f.write(tableau)
    return 1 if resultats and all(r.erreur for r in resultats) else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulation", action="store_true", help="données fictives, sans appel API")
    args = parser.parse_args()
    sys.exit(executer("simulation" if args.simulation else None))


if __name__ == "__main__":
    main()
