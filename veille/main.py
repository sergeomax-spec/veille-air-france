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
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from zoneinfo import ZoneInfo

import requests

from . import notifications, stockage
from .config import RACINE, Config, PeriodeHauteSaison, charger_config, charger_haute_saison, seuil_pour
from .offres import Offre, lien_reservation
from .sources import SOURCES, ErreurSource

PARIS = ZoneInfo("Europe/Paris")
FICHIER_TABLEAU = RACINE / "TABLEAU_DE_BORD.md"
SECRETS_REQUIS = {"duffel": "DUFFEL_TOKEN", "serpapi": "SERPAPI_KEY"}
MAX_LIGNES_TABLEAU = 30
MAX_DATES_PAR_ALERTE = 10


@dataclass
class Resultat:
    aller: dt.date
    retour: dt.date
    seuil: float
    periode: PeriodeHauteSaison | None
    meilleure: Offre | None
    erreur: str | None = None
    nb_offres_af: int = 0

    @property
    def cle(self) -> str:
        return f"{self.aller.isoformat()}_{self.retour.isoformat()}"

    @property
    def sous_seuil(self) -> bool:
        return self.meilleure is not None and self.meilleure.prix_eur < self.seuil

    @property
    def sejour(self) -> int:
        return (self.retour - self.aller).days


def euros(x: float | None) -> str:
    if x is None:
        return "—"
    return f"{x:,.0f} €".replace(",", " ")


def jour(d: dt.date) -> str:
    return d.strftime("%d/%m/%Y")


JOURS = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]


def jour_court(d: dt.date) -> str:
    return f"{JOURS[d.weekday()]} {d:%d/%m}"


class Limiteur:
    """Espace les départs de requêtes pour rester sous N requêtes par minute."""

    def __init__(self, par_minute: int):
        self.intervalle = 60.0 / par_minute
        self.verrou = threading.Lock()
        self.prochain = 0.0

    def attendre(self) -> None:
        with self.verrou:
            maintenant = time.monotonic()
            depart = max(maintenant, self.prochain)
            self.prochain = depart + self.intervalle
        time.sleep(max(0.0, depart - maintenant))


def bonne_famille(offre: Offre, famille: str) -> bool:
    """Vrai si l'aller ET le retour sont dans la famille tarifaire voulue (ex. Standard).

    Une offre sans famille connue (source qui ne la fournit pas) est conservée.
    """
    if not famille or not offre.marque:
        return True
    return all(m.strip().lower() == famille.lower() for m in offre.marque.split("/"))


def interroger(cfg: Config, periodes, source: str) -> list[Resultat]:
    rechercher = SOURCES[source]
    local = threading.local()
    limiteur = Limiteur(cfg.requetes_par_minute) if source != "simulation" else None

    def une_paire(paire: tuple[dt.date, dt.date]) -> Resultat:
        aller, retour = paire
        seuil, periode = seuil_pour(aller, retour, periodes, cfg.seuil_eur)
        if not hasattr(local, "session"):
            local.session = requests.Session()
        try:
            if limiteur:
                limiteur.attendre()
            offres = [o for o in rechercher(cfg, aller, retour, local.session)
                      if o.uniquement_compagnie and bonne_famille(o, cfg.famille_tarifaire)]
            meilleure = min(offres, key=lambda o: o.prix_eur) if offres else None
            return Resultat(aller, retour, seuil, periode, meilleure, nb_offres_af=len(offres))
        except (ErreurSource, requests.RequestException, ValueError) as e:
            return Resultat(aller, retour, seuil, periode, None, erreur=str(e))

    with ThreadPoolExecutor(max_workers=cfg.requetes_paralleles) as pool:
        resultats = list(pool.map(une_paire, cfg.paires))

    for r in resultats:
        if r.erreur:
            print(f"{jour(r.aller)} → {jour(r.retour)} : ERREUR {r.erreur}")
        else:
            print(f"{jour(r.aller)} → {jour(r.retour)} ({r.sejour} j) : "
                  f"{euros(r.meilleure.prix_eur) if r.meilleure else 'aucune offre AF'} "
                  f"[{r.nb_offres_af} offre(s) AF] (seuil {euros(r.seuil)})")
    return resultats


def message_alerte(cfg: Config, a_signaler: list[Resultat], nb_paires: int, nb_offres: int) -> tuple[str, str]:
    tries = sorted(a_signaler, key=lambda r: r.meilleure.prix_eur)
    meilleur = tries[0].meilleure.prix_eur
    sujet = f"✈️ Air France {cfg.origine}⇄{cfg.destination} dès {euros(meilleur)}"
    blocs = [f"<b>✈️ Air France {cfg.origine} ⇄ {cfg.destination} — {cfg.famille_tarifaire or 'tarif'} sous le seuil</b>\n"
             f"{nb_paires} combinaisons de dates · {nb_offres} offres Air France comparées"]
    for r in tries[:MAX_DATES_PAR_ALERTE]:
        o = r.meilleure
        bloc = (f"\n<b>{jour(r.aller)} → {jour(r.retour)} ({r.sejour} j) : {euros(o.prix_eur)}</b> "
                f"(seuil {euros(r.seuil)})\n{html.escape(o.resume())}")
        if o.devise != "EUR":
            bloc += f"\nPrix source : {o.prix_origine:,.0f} {o.devise}".replace(",", " ")
        if r.periode:
            bloc += f"\n🔥 Haute saison « {html.escape(r.periode.libelle)} »"
            if r.periode.tarif_reference_eur:
                ecart = o.prix_eur - r.periode.tarif_reference_eur
                bloc += f" — réf. {euros(r.periode.tarif_reference_eur)} ({'+' if ecart >= 0 else '−'}{euros(abs(ecart))})"
        bloc += f'\n<a href="{lien_reservation(cfg.origine, cfg.destination, r.aller, r.retour, cfg.adultes)}">Voir / réserver</a>'
        blocs.append(bloc)
    if len(tries) > MAX_DATES_PAR_ALERTE:
        blocs.append(f"\n… et {len(tries) - MAX_DATES_PAR_ALERTE} autre(s) date(s) sous le seuil "
                     f"(voir TABLEAU_DE_BORD.md)")
    return sujet, "\n".join(blocs)


def message_rapport(cfg: Config, resultats: list[Resultat], nb_offres: int, a_la_demande: bool,
                    maintenant: dt.datetime) -> tuple[str, str]:
    """Résumé envoyé à chaque passage ou sur demande : les N meilleurs tarifs, sous le seuil ou non."""
    famille = cfg.famille_tarifaire or "toutes familles"
    avec_prix = sorted((r for r in resultats if r.meilleure), key=lambda r: r.meilleure.prix_eur)
    sous = [r for r in avec_prix if r.sous_seuil]
    nb_erreurs = sum(1 for r in resultats if r.erreur)
    origine = "🔎 Recherche demandée" if a_la_demande else "⏱ Passage automatique"
    entete = (f"<b>✈️ Air France {cfg.origine} ⇄ {cfg.destination} — Economy {html.escape(famille)}</b>\n"
              f"{origine} · {maintenant.astimezone(PARIS):%d/%m à %H:%M}\n"
              f"{len(resultats)} combinaisons de dates · {nb_offres} offres comparées")
    if nb_erreurs:
        entete += f" · ⚠️ {nb_erreurs} en erreur"
    if not avec_prix:
        detail = (f"\n\nAucune offre {html.escape(famille)} trouvée."
                  + (f"\nErreur : {html.escape((next(r.erreur for r in resultats if r.erreur) or '')[:200])}"
                     if nb_erreurs else ""))
        return f"Air France {cfg.origine}⇄{cfg.destination} : aucune offre", entete + detail

    bilan = (f"\n🟢 <b>{len(sous)} combinaison(s) sous {euros(cfg.seuil_eur)}</b>" if sous
             else f"\nAucune combinaison sous {euros(cfg.seuil_eur)} pour l'instant")
    lignes = [entete, bilan, f"\n<b>Les {min(cfg.lignes_rapport, len(avec_prix))} meilleurs tarifs :</b>"]
    for i, r in enumerate(avec_prix[:cfg.lignes_rapport], start=1):
        o = r.meilleure
        pastille = "🟢" if r.sous_seuil else "⚪️"
        lien = lien_reservation(cfg.origine, cfg.destination, r.aller, r.retour, cfg.adultes)
        ligne = (f"{i}. {pastille} <b>{euros(o.prix_eur)}</b> — {jour_court(r.aller)} → {jour_court(r.retour)} "
                 f"({r.sejour} j)\n    {html.escape(' + '.join(o.vols_aller))} / "
                 f"{html.escape(' + '.join(o.vols_retour) or '—')} · <a href=\"{lien}\">Réserver</a>")
        if r.periode:
            ligne += f" · 🔥 {html.escape(r.periode.libelle)}"
        lignes.append(ligne)
    lignes.append("\nEnvoyez /recherche pour relancer une recherche.")
    sujet = f"✈️ Air France {cfg.origine}⇄{cfg.destination} dès {euros(avec_prix[0].meilleure.prix_eur)}"
    return sujet, "\n".join(lignes)


def ecrire_tableau(cfg: Config, resultats: list[Resultat], periodes, source: str,
                   maintenant: dt.datetime, plus_bas: dict) -> str:
    nb_offres = sum(r.nb_offres_af for r in resultats)
    nb_erreurs = sum(1 for r in resultats if r.erreur)
    avec_prix = sorted((r for r in resultats if r.meilleure), key=lambda r: r.meilleure.prix_eur)
    sous = [r for r in avec_prix if r.sous_seuil]

    lignes = [
        f"# ✈️ Veille Air France {cfg.origine} ⇄ {cfg.destination} (aller-retour)",
        "",
        f"**Dernier passage :** {maintenant.astimezone(PARIS):%d/%m/%Y à %H:%M} (heure de Paris) · "
        f"**Source :** {source} · **Seuil par défaut :** {euros(cfg.seuil_eur)} · "
        f"**Tarif :** Economy {cfg.famille_tarifaire or 'toutes familles'}",
        "",
        f"**Couverture :** {len(resultats)} combinaisons de dates testées "
        f"(aller et retour d'ici 20 jours, séjour ≤ 10 jours) · **{nb_offres} offres Air France comparées**"
        + (f" · ⚠️ {nb_erreurs} recherche(s) en erreur" if nb_erreurs else ""),
        "",
    ]
    if avec_prix:
        m = avec_prix[0]
        lignes += [f"### 🏆 Meilleur tarif : {euros(m.meilleure.prix_eur)} — "
                   f"{jour(m.aller)} → {jour(m.retour)} ({m.sejour} j)", ""]
    lignes.append(f"### 🟢 {len(sous)} combinaison(s) sous le seuil" if sous
                  else "### Aucune combinaison sous le seuil pour l'instant")
    lignes += ["", f"_Les {MAX_LIGNES_TABLEAU} tarifs les plus bas :_", "",
               "| Aller (NSI) | Retour (CDG) | Séjour | Meilleur prix AF | Seuil | Plus bas vu | Vols | Haute saison | Réserver |",
               "|---|---|---:|---:|---:|---:|---|---|---|"]
    for r in avec_prix[:MAX_LIGNES_TABLEAU]:
        prix = ("🟢 **" + euros(r.meilleure.prix_eur) + "**") if r.sous_seuil else euros(r.meilleure.prix_eur)
        vols = " + ".join(r.meilleure.vols_aller) + " / " + (" + ".join(r.meilleure.vols_retour) or "—")
        bas = (plus_bas.get(r.cle) or {}).get("prix_eur")
        lignes.append(f"| {jour(r.aller)} | {jour(r.retour)} | {r.sejour} j | {prix} | {euros(r.seuil)} | "
                      f"{euros(bas)} | {vols} | {r.periode.libelle if r.periode else ''} | "
                      f"[Air France]({lien_reservation(cfg.origine, cfg.destination, r.aller, r.retour, cfg.adultes)}) |")
    sans_offre = sum(1 for r in resultats if not r.meilleure and not r.erreur)
    if sans_offre:
        lignes += ["", f"_{sans_offre} combinaison(s) sans aucune offre Air France disponible._"]
    if nb_erreurs:
        exemple = next(r.erreur for r in resultats if r.erreur)
        lignes += ["", f"⚠️ Exemple d'erreur : `{html.escape(exemple[:150])}`"]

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


def executer(source_forcee: str | None = None, a_la_demande: bool = False) -> int:
    cfg = charger_config()
    periodes = charger_haute_saison()
    source = source_forcee or cfg.fournisseur
    if source not in SOURCES:
        print(f"Source inconnue : {source} (choix : {', '.join(SOURCES)})")
        return 2
    maintenant = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)

    # Clé de la source absente : on s'arrête tout de suite, sans échec GitHub (pas d'e-mail),
    # avec au plus un rappel Telegram par jour (ou à chaque /recherche).
    secret = SECRETS_REQUIS.get(source)
    if secret and not os.environ.get(secret):
        etat = stockage.charger_etat()
        dernier = etat.get("rappel_configuration")
        if a_la_demande or not dernier or \
                maintenant - dt.datetime.fromisoformat(dernier) >= dt.timedelta(hours=24):
            notifications.envoyer(
                "Veille Air France en attente",
                f"⚠️ <b>Veille Air France en attente</b>\nLa clé <b>{secret}</b> n'est pas encore "
                f"enregistrée dans les secrets GitHub : aucune recherche n'a été faite.\n"
                f"Dès qu'elle sera ajoutée, les résumés toutes les 2 h et /recherche fonctionneront.")
            etat["rappel_configuration"] = maintenant.isoformat()
            stockage.enregistrer_etat(etat)
        print(f"En attente : secret {secret} manquant — aucune recherche lancée.")
        return 0

    print(f"Veille {cfg.origine}⇄{cfg.destination} — {len(cfg.paires)} combinaison(s) de dates — source {source}")

    debut = time.monotonic()
    resultats = interroger(cfg, periodes, source)
    nb_offres = sum(r.nb_offres_af for r in resultats)
    print(f"→ {nb_offres} offres Air France comparées en {time.monotonic() - debut:.0f} s")

    etat = stockage.charger_etat()
    etat.setdefault("alertes", {})
    plus_bas = etat.setdefault("plus_bas", {})

    # Plus bas prix vu par combinaison (on oublie les dates passées)
    for r in resultats:
        if r.meilleure and r.meilleure.prix_eur < (plus_bas.get(r.cle) or {}).get("prix_eur", float("inf")):
            plus_bas[r.cle] = {"prix_eur": r.meilleure.prix_eur, "horodatage": maintenant.isoformat()}
    aujourdhui = maintenant.astimezone(PARIS).date().isoformat()
    etat["plus_bas"] = plus_bas = {k: v for k, v in plus_bas.items() if k.split("_")[0] >= aujourdhui}

    # Historique allégé : meilleur tarif du passage + toutes les combinaisons sous le seuil
    avec_prix = sorted((r for r in resultats if r.meilleure), key=lambda r: r.meilleure.prix_eur)
    a_garder = {r.cle: r for r in avec_prix if r.sous_seuil}
    if avec_prix:
        a_garder.setdefault(avec_prix[0].cle, avec_prix[0])
    stockage.ajouter_historique([{
        "horodatage": maintenant.isoformat(), "aller": r.aller.isoformat(), "retour": r.retour.isoformat(),
        "prix_eur": r.meilleure.prix_eur, "prix_origine": r.meilleure.prix_origine,
        "devise": r.meilleure.devise,
        "vols": " + ".join(r.meilleure.vols_aller) + " / " + " + ".join(r.meilleure.vols_retour),
        "seuil_eur": r.seuil, "sous_seuil": int(r.sous_seuil),
        "periode_haute_saison": r.periode.libelle if r.periode else "", "source": source,
    } for r in a_garder.values()], cfg.historique_jours, maintenant=maintenant)

    # Alertes (anti-doublons)
    a_signaler = []
    for r in resultats:
        if r.sous_seuil and stockage.doit_alerter(etat["alertes"].get(r.cle), r.meilleure.prix_eur, maintenant,
                                                  cfg.baisse_minimale_eur, cfg.rappel_apres_heures):
            a_signaler.append(r)
        elif r.meilleure and not r.sous_seuil:
            etat["alertes"].pop(r.cle, None)  # repassé au-dessus : la prochaine baisse sera signalée
    en_panne = bool(resultats) and all(r.erreur for r in resultats)
    if (a_la_demande or cfg.rapport_a_chaque_passage) and not (en_panne and not a_la_demande):
        # Résumé complet (passage automatique ou recherche demandée par Telegram)
        sujet, corps = message_rapport(cfg, resultats, nb_offres, a_la_demande, maintenant)
        canaux = notifications.envoyer(sujet, corps)
        print(f"Résumé envoyé ({', '.join(canaux) or 'aucun canal'})")
        if canaux or source == "simulation":
            for r in a_signaler:
                etat["alertes"][r.cle] = {"prix_eur": r.meilleure.prix_eur, "horodatage": maintenant.isoformat()}
    elif a_signaler:
        sujet, corps = message_alerte(cfg, a_signaler, len(resultats), nb_offres)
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
    etat["dernier_bilan"] = {"combinaisons": len(resultats), "offres_af": nb_offres,
                             "erreurs": sum(1 for r in resultats if r.erreur)}
    stockage.enregistrer_etat(etat)

    tableau = ecrire_tableau(cfg, resultats, periodes, source, maintenant, plus_bas)
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume:
        with open(resume, "a", encoding="utf-8") as f:
            f.write(tableau)
    return 1 if resultats and all(r.erreur for r in resultats) else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulation", action="store_true", help="données fictives, sans appel API")
    parser.add_argument("--a-la-demande", action="store_true",
                        help="recherche lancée par l'utilisateur : le résumé est toujours envoyé")
    args = parser.parse_args()
    sys.exit(executer("simulation" if args.simulation else None, a_la_demande=args.a_la_demande))


if __name__ == "__main__":
    main()
