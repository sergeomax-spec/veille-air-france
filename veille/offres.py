"""Modèle commun aux sources de tarifs."""
from __future__ import annotations

import datetime as dt
import urllib.parse
from dataclasses import dataclass, field


@dataclass
class Offre:
    prix_eur: float
    prix_origine: float
    devise: str
    vols_aller: list[str] = field(default_factory=list)
    vols_retour: list[str] = field(default_factory=list)
    depart_aller: str = ""
    depart_retour: str = ""
    escales: int = 0
    uniquement_compagnie: bool = True  # tous les segments vendus par la compagnie surveillée
    marque: str = ""                   # famille tarifaire (Light, Standard, Flex…)

    def resume(self) -> str:
        aller = " + ".join(self.vols_aller) or "?"
        retour = " + ".join(self.vols_retour) or "détail non fourni"
        txt = f"[{self.marque}] " if self.marque else ""
        txt += f"Aller {aller}"
        if self.depart_aller:
            txt += f" (dép. {self.depart_aller})"
        txt += f" · Retour {retour}"
        if self.depart_retour:
            txt += f" (dép. {self.depart_retour})"
        return txt


def lien_reservation(origine: str, destination: str, aller: dt.date, retour: dt.date, adultes: int = 1) -> str:
    """Lien direct vers la page d'offres airfrance.fr pour ces dates.

    Ouvert dans un navigateur connecté au compte Flying Blue, il affiche les conditions du membre.
    """
    connexions = (f"{origine}:A:{aller:%Y%m%d}>{destination}:A-"
                  f"{destination}:A:{retour:%Y%m%d}>{origine}:A")
    pax = f"{adultes}:0:0:0:0:0:0:0"
    return ("https://wwws.airfrance.fr/search/offers?pax=" + pax
            + "&cabinClass=ECONOMY&activeConnection=0&connections="
            + urllib.parse.quote(connexions, safe=":-") + "&bookingFlow=LEISURE")
