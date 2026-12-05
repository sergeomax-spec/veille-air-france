"""Envoi des alertes : Telegram et/ou e-mail (selon les secrets configurés)."""
from __future__ import annotations

import html
import os
import re
import smtplib
import ssl
from email.message import EmailMessage

import requests


def _telegram(texte_html: str) -> bool:
    jeton, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (jeton and chat):
        return False
    r = requests.post(
        f"https://api.telegram.org/bot{jeton}/sendMessage",
        json={"chat_id": chat, "text": texte_html, "parse_mode": "HTML",
              "disable_web_page_preview": True},
        timeout=30,
    )
    if r.status_code >= 400:
        print(f"[alerte] Telegram a refusé le message : {r.status_code} {r.text[:200]}")
        return False
    return True


def _email(sujet: str, texte_html: str) -> bool:
    hote, dest = os.environ.get("SMTP_HOST"), os.environ.get("EMAIL_TO")
    utilisateur, mdp = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    if not (hote and dest and utilisateur and mdp):
        return False
    port = int(os.environ.get("SMTP_PORT", "465"))
    msg = EmailMessage()
    msg["Subject"] = sujet
    msg["From"] = os.environ.get("EMAIL_FROM", utilisateur)
    msg["To"] = dest
    texte_brut = html.unescape(re.sub(r"<[^>]+>", "", texte_html))
    msg.set_content(texte_brut)
    msg.add_alternative("<html><body style='font-family:Arial,sans-serif'>"
                        + texte_html.replace("\n", "<br>") + "</body></html>", subtype="html")
    contexte = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(hote, port, context=contexte, timeout=30) as s:
            s.login(utilisateur, mdp)
            s.send_message(msg)
    else:
        with smtplib.SMTP(hote, port, timeout=30) as s:
            s.starttls(context=contexte)
            s.login(utilisateur, mdp)
            s.send_message(msg)
    return True


def envoyer(sujet: str, texte_html: str) -> list[str]:
    """Envoie sur tous les canaux configurés ; renvoie la liste des canaux utilisés."""
    canaux = []
    for nom, fonction in (("telegram", lambda: _telegram(texte_html)),
                          ("email", lambda: _email(sujet, texte_html))):
        try:
            if fonction():
                canaux.append(nom)
        except Exception as e:  # une panne de canal ne doit pas bloquer la veille
            print(f"[alerte] Échec {nom} : {e}")
    if not canaux:
        print("[alerte] Aucun canal configuré ou disponible — message :\n" + texte_html)
    return canaux
