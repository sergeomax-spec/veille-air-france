"""Lit les messages envoyés au bot Telegram et repère la commande /recherche.

Seuls les messages venant de TELEGRAM_CHAT_ID (vous) sont pris en compte.
Écrit `lancer=true` dans GITHUB_OUTPUT si une recherche est demandée.

    python -m veille.commandes
"""
from __future__ import annotations

import os
import sys

import requests

from .notifications import envoyer

MOTS_RECHERCHE = ("/recherche", "recherche", "/prix", "prix", "/go", "go", "/start")
MOTS_AIDE = ("/aide", "aide", "/help", "help")

AIDE = ("<b>✈️ Veille Air France NSI ⇄ CDG</b>\n"
        "• /recherche — lance tout de suite une recherche (résultat en 3 à 5 min)\n"
        "• /aide — ce message\n\n"
        "Sans rien faire, vous recevez aussi un résumé automatique toutes les 2 heures.")


def lire_commandes(jeton: str, chat_autorise: str) -> tuple[bool, bool, set]:
    """Renvoie (recherche_demandee, aide_demandee, chats_inconnus) et marque les messages comme lus."""
    base = f"https://api.telegram.org/bot{jeton}"
    r = requests.get(f"{base}/getUpdates", params={"timeout": 0, "allowed_updates": '["message"]'}, timeout=30)
    r.raise_for_status()
    mises_a_jour = r.json().get("result") or []
    if not mises_a_jour:
        print("Diagnostic : 0 message en attente pour ce bot")
        return False, False, set()

    recherche = aide = False
    inconnus: set = set()
    for maj in mises_a_jour:
        message = maj.get("message") or {}
        if str((message.get("chat") or {}).get("id")) != str(chat_autorise):
            inconnus.add((message.get("chat") or {}).get("id"))
            continue  # message d'un inconnu : ignoré
        texte = (message.get("text") or "").strip().lower().split("@")[0]
        premier_mot = texte.split()[0] if texte else ""
        if premier_mot in MOTS_RECHERCHE:
            recherche = True
        elif premier_mot in MOTS_AIDE or premier_mot:
            aide = True

    print(f"Diagnostic : {len(mises_a_jour)} message(s) reçu(s), dont {len(inconnus)} venant "
          f"d'une autre conversation que TELEGRAM_CHAT_ID")
    # Confirme la lecture : Telegram ne renverra plus ces messages
    dernier = max(m["update_id"] for m in mises_a_jour)
    requests.get(f"{base}/getUpdates", params={"offset": dernier + 1, "timeout": 0}, timeout=30)
    return recherche, aide, {c for c in inconnus if c is not None}


def main() -> int:
    jeton, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (jeton and chat):
        print("Secrets Telegram manquants")
        return 0
    try:
        recherche, aide, inconnus = lire_commandes(jeton, chat)
    except requests.RequestException as e:
        print(f"Lecture Telegram impossible : {e}")
        return 0

    for autre in inconnus:
        # Répond à un expéditeur non reconnu en lui donnant son identifiant (aide à la configuration)
        try:
            requests.post(f"https://api.telegram.org/bot{jeton}/sendMessage", timeout=30, json={
                "chat_id": autre, "parse_mode": "HTML",
                "text": ("🔒 Ce bot est réservé à son propriétaire.\n"
                         f"Votre identifiant Telegram est : <code>{autre}</code>\n"
                         "Si c'est vous, mettez ce numéro dans le secret GitHub <b>TELEGRAM_CHAT_ID</b>.")})
        except requests.RequestException:
            pass

    if recherche:
        envoyer("Recherche lancée", "🔎 <b>Recherche lancée</b> — je compare toutes les combinaisons "
                                     "de dates, résultat dans 3 à 5 minutes.")
    elif aide:
        envoyer("Aide", AIDE)
    print(f"recherche={recherche} aide={aide}")

    sortie = os.environ.get("GITHUB_OUTPUT")
    if sortie:
        with open(sortie, "a", encoding="utf-8") as f:
            f.write(f"lancer={'true' if recherche else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
