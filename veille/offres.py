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

    def resume(self) -> str:
        aller = " + ".join(self.vols_aller) or "?"
        retour = " + ".join(self.vols_retour) or "détail non fourni"
        txt = f"Aller {aller}"
        if self.depart_aller:
            txt += f" (dép. {self.depart_aller})"
        txt += f" · Retour {retour}"
        if self.depart_retour:
            txt += f" (dép. {self.depart_retour})"
        return txt


def lien_reservation(origine: str, destination: str, aller: dt.date, retour: dt.date) -> str:
    requete = (f"Flights from {origine} to {destination} on {aller.isoformat()} "
               f"through {retour.isoformat()} on Air France")
    return "https://www.google.com/travel/flights?hl=fr&curr=EUR&q=" + urllib.parse.quote(requete)
