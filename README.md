# ✈️ Veille tarifaire Air France — NSI ⇄ CDG

Agent automatique hébergé sur GitHub qui :

- vérifie **toutes les heures** les aller-retour (aller et retour d'ici 20 jours, séjour de 10 jours maximum) **Yaoundé (NSI) → Paris (CDG) → Yaoundé**, **uniquement Air France** (tous les vols vendus sous code AF) ;
- vous **alerte** (Telegram et/ou e-mail) dès qu'un tarif passe **sous 1 400 €** ;
- vous laisse un **espace pour saisir vos tarifs de haute saison**, avec un seuil d'alerte propre à chaque période ;
- tient un **historique des prix** et un **tableau de bord** (`TABLEAU_DE_BORD.md`) mis à jour à chaque passage.

Aucune machine ni serveur à gérer : tout tourne dans GitHub Actions.

---

## 1. Mise en place

### a) Dépôt
Déjà créé : `sergeomax-spec/veille-air-france` (privé).

### b) Choisir la source des tarifs

| Source | Ce qu'elle donne | Coût | Secret à créer |
|---|---|---|---|
| **Duffel** *(par défaut)* | Tarifs **NDC Air France en direct**, aller + retour détaillés | Recherche sans abonnement ; Duffel facture surtout à la réservation, mais peut facturer un volume de recherches très élevé sans réservation — vérifiez leurs conditions | `DUFFEL_TOKEN` |
| **SerpApi** | Prix Google Flights filtrés sur Air France | Forfait payant au nombre de recherches | `SERPAPI_KEY` |

- **Duffel** : créez un compte sur duffel.com, activez le **mode Live** (au nom de FTM CONSEIL), puis *Developers → Access tokens → Create token*. ⚠️ Un jeton **test** (`duffel_test_…`) ne renvoie que des vols fictifs : il faut un jeton **live** (`duffel_live_…`).
- **SerpApi** : compte sur serpapi.com → clé API. Puis mettez `fournisseur: serpapi` dans `config.yaml`.

### c) Recevoir les alertes
**Telegram (recommandé, gratuit, instantané sur téléphone)**
1. Dans Telegram, ouvrez **@BotFather** → `/newbot` → récupérez le **jeton** du bot.
2. Envoyez un message quelconque à votre nouveau bot.
3. Ouvrez `https://api.telegram.org/bot<JETON>/getUpdates` → notez `"chat":{"id": …}`.

**E-mail (facultatif)** : identifiants SMTP (ex. Gmail avec mot de passe d'application : `smtp.gmail.com`, port `465`).

### d) Enregistrer les secrets
Dépôt → **Settings → Secrets and variables → Actions → New repository secret** :

| Secret | Obligatoire | Exemple |
|---|---|---|
| `DUFFEL_TOKEN` | oui si Duffel | `duffel_live_…` |
| `SERPAPI_KEY` | oui si SerpApi | |
| `TELEGRAM_BOT_TOKEN` | pour Telegram | `123456:ABC…` |
| `TELEGRAM_CHAT_ID` | pour Telegram | `987654321` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO` | pour l'e-mail | |

### e) Premier lancement
**Actions → Veille Air France NSI-CDG → Run workflow**
- cochez *Mode simulation* pour un premier essai sans API (vous recevrez une alerte de test avec des prix fictifs) ;
- puis relancez sans cocher pour un vrai passage.

Ensuite, la veille tourne seule **toutes les heures**.

---

## 2. 🔥 Saisir vos tarifs haute saison

**Méthode 1 — Formulaire (aussi depuis l'appli GitHub mobile)**
**Actions → Ajouter / supprimer un tarif haute saison → Run workflow**, puis remplir :

| Champ | Exemple |
|---|---|
| Nom de la période | `Été 2027` |
| Début / Fin | `2027-07-01` / `2027-08-31` |
| Tarif de référence | `1650` |
| Seuil d'alerte | `1550` (vide = seuil par défaut 1 400 €) |

**Méthode 2 — Directement** : ouvrir `haute_saison.csv` → ✏️ → une ligne par période :
```
libelle,date_debut,date_fin,tarif_reference_eur,seuil_alerte_eur,notes
Été 2027,2027-07-01,2027-08-31,1650,1550,vacances scolaires
Fêtes 2027,2027-12-15,2028-01-05,1800,,
```

**Effet :** si l'aller (ou à défaut le retour) tombe dans une période :
- le seuil d'alerte devient celui de la période (s'il est renseigné) ;
- l'alerte et le tableau de bord indiquent l'écart avec votre tarif de référence.

---

## 3. Réglages (`config.yaml`)

| Paramètre | Rôle |
|---|---|
| `seuil_eur` | seuil par défaut (1 400 €) |
| `recherches.fenetre` | **réglage actif** : aller et retour entre aujourd'hui et J+20, séjour de 1 à 10 jours → les 155 combinaisons possibles sont testées à chaque passage |
| `recherches.dates_fixes` | couples précis aller/retour supplémentaires |
| `requetes_paralleles` / `requetes_par_minute` | débit vers Duffel (155 recherches ≈ 3 min par passage) |
| `max_correspondances` | `0` = vols directs uniquement |
| `max_recherches_par_execution` | garde-fou sur le volume d'appels |
| `alertes.baisse_minimale_eur` / `rappel_apres_heures` | anti-spam : nouvelle alerte seulement si le prix baisse encore, ou rappel toutes les 24 h |

---

## 4. Ce qu'il faut savoir

- **Heure** : le cron GitHub est en UTC et peut avoir quelques minutes de retard aux heures chargées.
- **Minutes GitHub Actions** : 720 passages par mois d'environ 3 à 4 min chacun, soit plus que le quota gratuit d'un dépôt **privé** (2 000 min/mois). Solutions : passer le dépôt en public (minutes illimitées, les secrets restent cachés) ou espacer les passages (cron `7 */2 * * *` = toutes les 2 h).
- **Coût Duffel** : 155 recherches par passage. Duffel facture 0,005 $ par recherche au-delà d'un ratio de 1 500 recherches par réservation. Un passage par heure, sans réservation, représente environ 111 000 recherches par mois.
- **Dépôt inactif** : GitHub suspend les tâches planifiées après 60 jours sans activité sur les dépôts publics. Les commits automatiques de l'historique maintiennent l'activité.
- **Prix** : prix pour l'ensemble des passagers, taxes incluses, tel que renvoyé par la source. Les tarifs en FCFA sont convertis à la parité fixe 655,957. Le tarif doit être reconfirmé à la réservation.
- **Panne** : si la source échoue 3 passages de suite, vous recevez une alerte « Veille en panne ».

## 5. Structure

```
config.yaml                 réglages
haute_saison.csv            vos tarifs haute saison
TABLEAU_DE_BORD.md          généré à chaque passage
data/historique.csv         historique des prix (180 jours)
data/etat.json              mémoire anti-doublons
veille/                     code Python (sources, alertes, rapport)
.github/workflows/          veille horaire + formulaire haute saison
tests/                      tests unitaires (pytest)
```

Test local : `pip install -r requirements.txt && python -m pytest && python -m veille.main --simulation`
