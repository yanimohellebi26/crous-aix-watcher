# Alerte logement CROUS — Aix-en-Provence

> **In English.** Rooms in CROUS student housing in Aix-en-Provence appear at any time of day. This script asks the public search API every 15 minutes and sends an email when a new room appears in the area. It uses nothing beyond the Python standard library and runs for free on GitHub Actions, with no computer left on. It only warns you: booking is still done by hand, on the official site. There is no online demo.

Envoie un **email** dès qu'un logement CROUS se **libère** dans la zone recherchée
(par défaut Aix-en-Provence). Le script interroge l'API publique du site
[trouverunlogement.lescrous.fr](https://trouverunlogement.lescrous.fr) et te
prévient uniquement pour les **nouveaux** logements (pas de spam).

![E-mail d'alerte : deux nouveaux logements à Aix-en-Provence, un studio à 322 € et un T1 à 355 € par mois](docs/alerte.png)

Message composé par le script à partir des deux logements relevés le 22 décembre
2026, affiché en local avec des adresses d'exemple. En usage réel, chaque logement
est suivi du lien vers sa fiche ; il manque ici, car le relevé ne l'avait pas gardé.

- **Zéro dépendance** : Python 3.9+ et la bibliothèque standard uniquement.
- **3 façons de le lancer** : PC local, Planificateur de tâches Windows, ou
  GitHub Actions (24/7, gratuit, **sans PC allumé**).

```mermaid
flowchart LR
    cron["GitHub Actions<br/>toutes les 15 min"] --> script["crous_watch.py"]
    script -->|"1. numéro de recherche en cours"| home["Page d'accueil<br/>du CROUS"]
    script -->|"2. zone, loyer, type"| api["API de recherche<br/>du CROUS"]
    script <-->|"3. logements déjà vus"| state[("state.json<br/>cache Actions")]
    script -->|"4. seulement s'il y a du nouveau"| mail["E-mail<br/>Gmail SMTP"]
```

Sortie réelle du 22 décembre 2026 (`python crous_watch.py --once --dry-run`) :

```text
[2026-12-22 13:04:14] 2 logement(s) dispo, dont 2 nouveau(x).
[2026-12-22 13:04:14]   NOUVEAU: STUDIO | residence: CITE INTERNATIONALE | Aix-Marseille Avignon | 17.8-19.3 m² | 322 €/mois | Rue de Cuques - 13621 AIX EN PROVENCE cedex 01
[2026-12-22 13:04:14]   NOUVEAU: T1 | residence: RESIDENCE LA VERDIERE | Aix-Marseille Avignon | 16.64-27.84 m² | 355 €/mois | 23 bis, Rue de la Verdière ZAC Jas de Bouffan - 13090 Aix-en-Provence
[2026-12-22 13:04:14] (--dry-run : email non envoye)
```

**Le piège rencontré.** Le site change le numéro de sa recherche au fil des
campagnes (`/tools/47`, puis `/tools/48`). L'ancien numéro continue de répondre,
avec « 0 logement » et sans erreur : l'alerte se taisait alors que des logements
étaient libres. Le script lit maintenant ce numéro sur la page d'accueil à chaque
passage, et échoue de façon visible si la réponse n'a plus la forme attendue.

---

## 1. Créer le mot de passe d'application Gmail

Gmail refuse ton mot de passe normal pour les scripts. Il faut un
**mot de passe d'application** (gratuit, 2 min) :

1. Active la **validation en 2 étapes** sur ton compte Google si ce n'est pas fait.
2. Va sur <https://myaccount.google.com/apppasswords>.
3. Crée un mot de passe (nom au choix, ex. « crous »). Google affiche 16 caractères.
4. Copie ces 16 caractères → c'est ton `GMAIL_APP_PASSWORD`.

Puis copie `.env.example` en `.env` et remplis-le.

---

## 2. Lancer en local

```bash
# Test sans envoyer d'email (verifie juste que l'API repond)
python crous_watch.py --once --dry-run

# Une seule verification (envoie un email si nouveau logement)
python crous_watch.py --once

# Boucle continue (verifie toutes les POLL_MINUTES) — laisse le terminal ouvert
python crous_watch.py
```

> En local, charge le `.env` avant de lancer. Sous PowerShell :
> ```powershell
> Get-Content .env | Where-Object { $_ -and $_ -notmatch '^#' } | ForEach-Object {
>   $k,$v = $_ -split '=',2; [Environment]::SetEnvironmentVariable($k, $v)
> }
> python crous_watch.py --once
> ```

---

## 3. Automatique 24/7 SANS PC allumé → GitHub Actions (recommandé)

Le script tourne sur les serveurs de GitHub, gratuitement, toutes les 15 min.

1. Crée un dépôt GitHub **privé** et pousse ce dossier :
   ```bash
   git init && git add . && git commit -m "crous watcher"
   git branch -M main
   git remote add origin https://github.com/<ton-user>/crous-aix-watcher.git
   git push -u origin main
   ```
2. Sur GitHub : **Settings → Secrets and variables → Actions → New repository secret**.
   Ajoute :
   - `GMAIL_USER` = ton adresse Gmail
   - `GMAIL_APP_PASSWORD` = les 16 caractères de l'étape 1
   - `ALERT_TO` = l'adresse qui reçoit l'alerte (souvent la même)
3. Onglet **Actions** → active les workflows. C'est tout : il tourne tout seul.
   Le bouton **Run workflow** permet de tester à la main.

> Le fichier d'état (logements déjà vus) est conservé entre les exécutions via le
> cache GitHub Actions → pas d'emails en double. Aucune permission d'écriture requise.
>
> Note : le cron GitHub est en **UTC** et peut être décalé de quelques minutes
> quand leurs serveurs sont chargés.
>
> Dans un dépôt public, GitHub **suspend le cron après 60 jours sans activité**.
> Pour le relancer : onglet **Actions** → *Surveillance logement CROUS* →
> **Enable workflow**, ou `gh workflow enable crous.yml`.

---

## 4. Alternative : Planificateur de tâches Windows

Si tu préfères que ça tourne sur ton PC (seulement quand il est allumé) :

1. Ouvre le **Planificateur de tâches** → *Créer une tâche de base*.
2. Déclencheur : *Quotidien*, puis *Répéter toutes les 15 minutes* pendant 1 jour.
3. Action : *Démarrer un programme*
   - Programme : `python`
   - Arguments : `crous_watch.py --once`
   - Démarrer dans : le chemin de ce dossier
4. Renseigne les variables d'environnement dans les **Variables d'environnement
   Windows** (ou passe par un petit `.bat` qui les définit avant d'appeler python).

---

## Configurer une autre ville / un loyer max

Tout est piloté par variables d'environnement (voir `.env.example`) :

- `BOUNDS` : `lon1,lat1,lon2,lat2` de la zone. Pour une autre ville, fais une
  recherche sur le site et copie les `bounds=...` depuis l'URL (remplace les `_`
  par des `,`).
- `SEARCH_LABEL` : le nom affiché dans l'email.
- `PRICE_MAX` : loyer maximum en euros.
- `OCCUPATION_MODES` : `alone`, `couple`, `house_sharing`, ou vide pour tout.
- `TOOL_ID` : force le numéro de recherche du site si la détection échoue.

---

## Tests

```bash
python -m unittest discover tests
```

Ils tournent hors ligne, sans appel au CROUS ni e-mail, et à chaque push dans
GitHub Actions (Python 3.9 et 3.13).

## Licence

[MIT](LICENSE)
