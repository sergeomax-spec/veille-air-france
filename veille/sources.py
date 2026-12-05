"""Sources de tarifs : Duffel (NDC Air France), SerpApi (Google Flights), simulation."""
from __future__ import annotations

import datetime as dt
import email.utils
import os
import random
import time

import requests

from .config import Config, vers_eur
from .offres import Offre

CLASSES_SERPAPI = {"economy": 1, "premium_economy": 2, "business": 3, "first": 4}


class ErreurSource(RuntimeError):
    pass


def _attente_limite(reset: str | None) -> float:
    """Secondes à attendre d'après l'en-tête ratelimit-reset (date HTTP ou secondes)."""
    if not reset:
        return 10.0
    try:
        return min(max(float(reset), 1.0), 60.0)
    except ValueError:
        pass
    try:
        fin = email.utils.parsedate_to_datetime(reset)
        return min(max((fin - dt.datetime.now(dt.timezone.utc)).total_seconds(), 1.0), 60.0)
    except (TypeError, ValueError):
        return 10.0


def _marque(noms: list) -> str:
    """Famille tarifaire de l'aller-retour : 'Standard', ou 'Light / Standard' si elles diffèrent."""
    propres = [str(n).strip() for n in noms if n]
    if not propres:
        return ""
    return propres[0] if len(set(p.lower() for p in propres)) == 1 else " / ".join(propres)


def _heure(iso: str) -> str:
    try:
        return dt.datetime.fromisoformat(iso).strftime("%d/%m %H:%M")
    except (TypeError, ValueError):
        return ""


# ------------------------------------------------------------------ Duffel
def rechercher_duffel(cfg: Config, aller: dt.date, retour: dt.date, session: requests.Session) -> list[Offre]:
    jeton = os.environ.get("DUFFEL_TOKEN")
    if not jeton:
        raise ErreurSource("Secret DUFFEL_TOKEN manquant")
    corps = {"data": {
        "slices": [
            {"origin": cfg.origine, "destination": cfg.destination, "departure_date": aller.isoformat()},
            {"origin": cfg.destination, "destination": cfg.origine, "departure_date": retour.isoformat()},
        ],
        "passengers": [{"type": "adult"} for _ in range(cfg.adultes)],
        "cabin_class": cfg.cabine,
        "max_connections": cfg.max_correspondances,
    }}
    for tentative in range(4):
        r = session.post(
            "https://api.duffel.com/air/offer_requests",
            params={"return_offers": "true", "supplier_timeout": "20000"},
            json=corps,
            headers={
                "Authorization": f"Bearer {jeton}",
                "Duffel-Version": "v2",
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "Content-Type": "application/json",
            },
            timeout=90,
        )
        if r.status_code != 429:
            break
        attente = _attente_limite(r.headers.get("ratelimit-reset"))
        time.sleep(attente + tentative * 5)
    if r.status_code >= 400:
        raise ErreurSource(f"Duffel HTTP {r.status_code} : {r.text[:300]}")

    offres = []
    for o in (r.json().get("data") or {}).get("offers") or []:
        tranches = o.get("slices") or []
        if len(tranches) != 2:
            continue
        segs = [s for t in tranches for s in (t.get("segments") or [])]
        que_af = bool(segs) and all(
            (s.get("marketing_carrier") or {}).get("iata_code") == cfg.compagnie for s in segs)

        def vols(t):
            return [f"{(s.get('marketing_carrier') or {}).get('iata_code', '')} "
                    f"{s.get('marketing_carrier_flight_number', '')}".strip()
                    for s in t.get("segments") or []]

        def depart(t):
            segments = t.get("segments") or []
            return _heure(segments[0].get("departing_at")) if segments else ""

        try:
            prix = float(o["total_amount"])
            prix_eur = vers_eur(prix, o["total_currency"], cfg.taux_change)
        except (KeyError, ValueError):
            continue
        offres.append(Offre(
            prix_eur=prix_eur, prix_origine=prix, devise=o["total_currency"],
            vols_aller=vols(tranches[0]), vols_retour=vols(tranches[1]),
            depart_aller=depart(tranches[0]), depart_retour=depart(tranches[1]),
            escales=max(len(t.get("segments") or []) - 1 for t in tranches),
            uniquement_compagnie=que_af,
            marque=_marque([t.get("fare_brand_name") for t in tranches]),
        ))
    return offres


# ------------------------------------------------------------------ SerpApi
def rechercher_serpapi(cfg: Config, aller: dt.date, retour: dt.date, session: requests.Session) -> list[Offre]:
    cle = os.environ.get("SERPAPI_KEY")
    if not cle:
        raise ErreurSource("Secret SERPAPI_KEY manquant")
    params = {
        "engine": "google_flights", "type": 1,
        "departure_id": cfg.origine, "arrival_id": cfg.destination,
        "outbound_date": aller.isoformat(), "return_date": retour.isoformat(),
        "currency": "EUR", "hl": "fr", "gl": "fr",
        "include_airlines": cfg.compagnie, "adults": cfg.adultes,
        "travel_class": CLASSES_SERPAPI.get(cfg.cabine, 1),
        "stops": {0: 1, 1: 2}.get(cfg.max_correspondances, 3),
        "api_key": cle,
    }
    r = session.get("https://serpapi.com/search.json", params=params, timeout=90)
    if r.status_code >= 400:
        raise ErreurSource(f"SerpApi HTTP {r.status_code} : {r.text[:300]}")
    donnees = r.json()
    if donnees.get("error") and "no results" not in donnees["error"].lower():
        raise ErreurSource(f"SerpApi : {donnees['error']}")

    offres = []
    for o in (donnees.get("best_flights") or []) + (donnees.get("other_flights") or []):
        if "price" not in o:
            continue
        segs = o.get("flights") or []
        numeros = [s.get("flight_number", "") for s in segs]
        offres.append(Offre(
            prix_eur=float(o["price"]), prix_origine=float(o["price"]), devise="EUR",
            vols_aller=numeros,
            depart_aller=_heure(((segs[0].get("departure_airport") or {}).get("time", "")).replace(" ", "T"))
            if segs else "",
            escales=max(len(segs) - 1, 0),
            uniquement_compagnie=bool(numeros) and all(n.startswith(cfg.compagnie + " ") for n in numeros),
        ))
    return offres


# ------------------------------------------------------------------ Simulation
def rechercher_simulation(cfg: Config, aller: dt.date, retour: dt.date, session) -> list[Offre]:
    """Données fictives pour tester l'outil sans clé API (python -m veille.main --simulation)."""
    graine = random.Random(f"{aller}{retour}{dt.datetime.now():%Y%m%d%H}")
    offres = []
    for marque, mini, maxi in (("Light", 950, 1600), ("Standard", 1050, 1700), ("Flex", 1250, 1900)):
        prix = round(graine.uniform(mini, maxi), 2)
        offres.append(Offre(prix_eur=prix, prix_origine=prix, devise="EUR",
                            vols_aller=["AF 901"], vols_retour=["AF 900"],
                            depart_aller=f"{aller:%d/%m} 23:15", depart_retour=f"{retour:%d/%m} 12:00",
                            marque=marque))
    offres.append(Offre(prix_eur=900, prix_origine=900, devise="EUR",
                        vols_aller=["SN 370", "AF 1041"], uniquement_compagnie=False))
    return offres


SOURCES = {
    "duffel": rechercher_duffel,
    "serpapi": rechercher_serpapi,
    "simulation": rechercher_simulation,
}
