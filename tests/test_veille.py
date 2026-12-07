import datetime as dt

from veille.config import (PeriodeHauteSaison, charger_haute_saison, construire_paires,
                           enregistrer_haute_saison, seuil_pour, vers_eur)
from veille.stockage import doit_alerter

AUJ = dt.date(2026, 12, 6)


def test_grille_et_dates_fixes():
    paires = construire_paires({
        "dates_fixes": [{"aller": "2027-01-15", "retour": "2027-02-05"}, {"aller": "2026-01-01", "retour": "2026-01-10"}],
        "grille": {"actif": True, "premier_depart_jours": 14, "dernier_depart_jours": 28, "pas_jours": 7,
                   "durees_sejour_jours": [21]},
    }, AUJ, 50)
    assert (dt.date(2027, 1, 15), dt.date(2027, 2, 5)) in paires
    assert all(a > AUJ for a, _ in paires)          # dates passées ignorées
    assert len(paires) == 4                          # 3 grille + 1 fixe


def test_fenetre_20_jours_sejour_10_jours():
    paires = construire_paires({"fenetre": {"actif": True, "premier_depart_jours": 0, "jours_max": 20,
                                            "sejour_min_jours": 1, "sejour_max_jours": 10}}, AUJ, 500)
    assert len(paires) == 155                                     # toutes les combinaisons possibles
    assert all(AUJ <= a and r <= AUJ + dt.timedelta(days=20) for a, r in paires)
    assert all(1 <= (r - a).days <= 10 for a, r in paires)
    assert (AUJ, AUJ + dt.timedelta(days=10)) in paires
    assert (AUJ + dt.timedelta(days=19), AUJ + dt.timedelta(days=20)) in paires


def test_plafond_recherches():
    paires = construire_paires({"grille": {"actif": True, "premier_depart_jours": 1, "dernier_depart_jours": 300,
                                           "pas_jours": 1, "durees_sejour_jours": [7, 14]}}, AUJ, 25)
    assert len(paires) == 25


def test_seuil_haute_saison():
    ete = PeriodeHauteSaison("Été", dt.date(2027, 7, 1), dt.date(2027, 8, 31), 1650, 1550)
    noel = PeriodeHauteSaison("Noël", dt.date(2027, 12, 15), dt.date(2028, 1, 5), 1800, None)
    assert seuil_pour(dt.date(2027, 7, 10), dt.date(2027, 7, 31), [ete, noel], 1400) == (1550, ete)
    assert seuil_pour(dt.date(2027, 6, 20), dt.date(2027, 7, 5), [ete], 1400) == (1550, ete)  # retour en saison
    assert seuil_pour(dt.date(2027, 12, 20), dt.date(2028, 1, 10), [noel], 1400) == (1400, noel)  # pas de seuil saisi
    assert seuil_pour(dt.date(2027, 3, 1), dt.date(2027, 3, 20), [ete, noel], 1400) == (1400, None)


def test_conversion_fcfa():
    assert vers_eur(655957, "XAF", {}) == 1000.0
    assert vers_eur(1200, "EUR", {}) == 1200.0
    assert vers_eur(1080, "USD", {"USD": 1.08}) == 1000.0


def test_anti_doublons():
    t0 = dt.datetime(2026, 12, 6, 10, tzinfo=dt.timezone.utc)
    prec = {"prix_eur": 1300, "horodatage": t0.isoformat()}
    assert doit_alerter(None, 1300, t0, 20, 24)
    assert not doit_alerter(prec, 1295, t0 + dt.timedelta(hours=1), 20, 24)   # baisse trop faible
    assert doit_alerter(prec, 1270, t0 + dt.timedelta(hours=1), 20, 24)       # vraie baisse
    assert doit_alerter(prec, 1300, t0 + dt.timedelta(hours=24), 20, 24)      # rappel quotidien


def test_csv_aller_retour(tmp_path):
    f = tmp_path / "hs.csv"
    enregistrer_haute_saison([PeriodeHauteSaison("Été 2027", dt.date(2027, 7, 1), dt.date(2027, 8, 31),
                                                 1650, None, "test")], f)
    p = charger_haute_saison(f)[0]
    assert p.tarif_reference_eur == 1650 and p.seuil_alerte_eur is None and p.libelle == "Été 2027"


def test_famille_standard_et_lien_air_france():
    from veille.main import bonne_famille
    from veille.offres import Offre, lien_reservation
    std = Offre(1100, 1100, "EUR", marque="Standard")
    assert bonne_famille(std, "Standard")
    assert not bonne_famille(Offre(950, 950, "EUR", marque="Light"), "Standard")
    assert not bonne_famille(Offre(1000, 1000, "EUR", marque="Light / Standard"), "Standard")
    assert bonne_famille(Offre(900, 900, "EUR"), "Standard")          # famille inconnue : conservée
    lien = lien_reservation("NSI", "CDG", dt.date(2026, 12, 12), dt.date(2026, 12, 19))
    assert "connections=NSI:A:20261212%3ECDG:A-CDG:A:20261219%3ENSI:A" in lien


def test_commandes_telegram(monkeypatch):
    from veille import commandes

    class Rep:
        def __init__(self, data): self.data = data
        def raise_for_status(self): pass
        def json(self): return self.data

    appels = []
    def faux_get(url, params=None, timeout=None):
        appels.append(params)
        if "offset" in (params or {}):
            return Rep({"result": []})
        return Rep({"result": [
            {"update_id": 10, "message": {"chat": {"id": 999}, "text": "/recherche"}},      # inconnu : ignoré
            {"update_id": 11, "message": {"chat": {"id": 123}, "text": "Recherche"}},
        ]})
    monkeypatch.setattr(commandes.requests, "get", faux_get)
    assert commandes.lire_commandes("jeton", "123") == (True, False, {999})
    assert appels[-1]["offset"] == 12                                       # messages marqués comme lus

    def faux_get_inconnu(url, params=None, timeout=None):
        if "offset" in (params or {}):
            return Rep({"result": []})
        return Rep({"result": [{"update_id": 5, "message": {"chat": {"id": 999}, "text": "/recherche"}}]})
    monkeypatch.setattr(commandes.requests, "get", faux_get_inconnu)
    assert commandes.lire_commandes("jeton", "123") == (False, False, {999})


def test_rapport_telegram():
    from veille.main import Resultat, message_rapport
    from veille.config import charger_config
    from veille.offres import Offre
    cfg = charger_config(aujourdhui=AUJ)
    res = [Resultat(dt.date(2026, 12, 12), dt.date(2026, 12, 20), 1400, None,
                    Offre(1159, 1159, "EUR", ["AF 901"], ["AF 900"], marque="Standard"), nb_offres_af=1),
           Resultat(dt.date(2026, 12, 13), dt.date(2026, 12, 21), 1400, None,
                    Offre(1500, 1500, "EUR", ["AF 901"], ["AF 900"], marque="Standard"), nb_offres_af=1)]
    sujet, corps = message_rapport(cfg, res, 2, True, dt.datetime(2026, 12, 6, 10, tzinfo=dt.timezone.utc))
    assert "1\u202f159 €" in sujet and "🔎 Recherche demandée" in corps
    assert corps.index("1\u202f159 €") < corps.index("1\u202f500 €")                   # ordre croissant
    assert "sam. 12/12" in corps and "wwws.airfrance.fr" in corps and "🟢" in corps and "⚪️" in corps


def test_cle_absente_sans_echec(monkeypatch, tmp_path):
    from veille import main as m, stockage
    envoyes = []
    monkeypatch.delenv("DUFFEL_TOKEN", raising=False)
    monkeypatch.setattr(m.notifications, "envoyer", lambda s, c: envoyes.append(c) or ["telegram"])
    monkeypatch.setattr(stockage, "FICHIER_ETAT", tmp_path / "etat.json")
    monkeypatch.setattr(stockage.charger_etat, "__defaults__", (tmp_path / "etat.json",))
    monkeypatch.setattr(stockage.enregistrer_etat, "__defaults__", (tmp_path / "etat.json",))
    assert m.executer("duffel") == 0 and len(envoyes) == 1      # pas d'échec, 1 rappel
    assert m.executer("duffel") == 0 and len(envoyes) == 1      # pas de 2e rappel le même jour
    assert m.executer("duffel", a_la_demande=True) == 0 and len(envoyes) == 2   # /recherche : toujours prévenu
