#!/usr/bin/env python3
"""Alerte email quand un logement CROUS se libère (par defaut : Aix-en-Provence).

Interroge l'API publique du site trouverunlogement.lescrous.fr et envoie un
email (Gmail SMTP) des qu'un NOUVEAU logement apparait dans la zone recherchee.

Aucune dependance externe : uniquement la bibliotheque standard Python 3.9+.
Se lance donc partout (PC local, serveur, GitHub Actions) sans `pip install`.

Configuration via variables d'environnement (voir .env.example) :
    GMAIL_USER            adresse Gmail expeditrice           (requis pour l'email)
    GMAIL_APP_PASSWORD    mot de passe d'application Gmail     (requis pour l'email)
    ALERT_TO              destinataire (defaut = GMAIL_USER)
    STATE_FILE            fichier d'etat JSON (defaut ./state.json)
    POLL_MINUTES          intervalle en mode boucle (defaut 15)
    PRICE_MAX             loyer max en euros (defaut 100000 = pas de filtre)
    SEARCH_LABEL          libelle affiche dans l'email (defaut "Aix-en-Provence")
    BOUNDS                "lon1,lat1,lon2,lat2" de la zone (defaut = Aix)

Usage :
    python crous_watch.py --once     # une seule verification (cron / Task Scheduler)
    python crous_watch.py            # boucle infinie toutes les POLL_MINUTES
    python crous_watch.py --once --dry-run   # test sans envoyer d'email
"""
from __future__ import annotations

import argparse
import json
import os
import smtplib
import ssl
import sys
import time
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

API_URL = "https://trouverunlogement.lescrous.fr/api/fr/search/47"
SEARCH_PAGE = (
    "https://trouverunlogement.lescrous.fr/tools/47/search"
    "?bounds=5.2694745_43.6259224_5.5063013_43.4461058&locationName=Aix-en-Provence"
)
# Zone par defaut : Aix-en-Provence (bounds copies depuis l'URL du site).
DEFAULT_BOUNDS = "5.2694745,43.6259224,5.5063013,43.4461058"


def log(msg: str) -> None:
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def parse_bounds(raw: str) -> list[dict[str, float]]:
    """'lon1,lat1,lon2,lat2' -> les deux coins attendus par l'API."""
    try:
        lon1, lat1, lon2, lat2 = (float(x) for x in raw.split(","))
    except ValueError as exc:  # noqa: BLE001
        raise SystemExit(f"BOUNDS invalide ({raw!r}) : attendu 'lon1,lat1,lon2,lat2'") from exc
    return [{"lon": lon1, "lat": lat1}, {"lon": lon2, "lat": lat2}]


def fetch_listings(bounds: list[dict[str, float]], price_max: int,
                   occupation_modes: list[str]) -> list[dict]:
    """Interroge l'API CROUS et renvoie la liste des logements disponibles.

    `price_max` est en euros ; l'API attend des centimes -> on multiplie par 100.
    `occupation_modes` filtre le type de logement : ["alone"] (individuel),
    ["couple"], ["house_sharing"] (colocation), ou [] pour tout.
    Le corps reproduit exactement la requete du site (endpoint /search/47).
    """
    body = {
        "idTool": 47,
        "need_aggregation": False,
        "page": 1,
        "pageSize": 100,
        "sector": None,
        "occupationModes": occupation_modes,
        "location": bounds,
        "residence": None,
        "precision": 5,
        "equipment": [],
        "price": {"max": price_max * 100},
        "area": {"min": 0},
        "adaptedPmr": False,
        "toolMechanism": "residual",
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (crous-aix-watcher)",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (URL fixe, de confiance)
        payload = json.load(resp)
    return payload.get("results", {}).get("items", []) or []


def _first(item: dict, *keys: str) -> str:
    """Renvoie la premiere valeur non vide parmi plusieurs cles possibles."""
    for key in keys:
        val = item.get(key)
        if isinstance(val, dict):
            val = val.get("label") or val.get("name") or val.get("value")
        if val:
            return str(val)
    return ""


def _rent_euros(item: dict) -> str:
    """Loyer mensuel formate en euros (l'API renvoie des centimes)."""
    modes = item.get("occupationModes") or []
    if modes and isinstance(modes[0], dict):
        rent = (modes[0].get("rent") or {}).get("min")
        if isinstance(rent, (int, float)):
            return f"{rent / 100:.0f} €/mois"
    return ""


def _area(item: dict) -> str:
    area = item.get("area") or {}
    lo, hi = area.get("min"), area.get("max")
    if lo and hi and lo != hi:
        return f"{lo:g}-{hi:g} m²"
    if lo:
        return f"{lo:g} m²"
    return ""


def describe(item: dict) -> str:
    """Une ligne lisible pour un logement (structure reelle de l'API /search/47)."""
    residence = item.get("residence") if isinstance(item.get("residence"), dict) else {}
    title = _first(item, "label", "title", "name") or "Logement CROUS"
    res_name = _first(residence, "label", "name")
    city = _first(residence.get("entity", {}) if isinstance(residence.get("entity"), dict) else {}, "name")
    address = residence.get("address") if isinstance(residence, dict) else None

    parts = [title]
    if res_name:
        parts.append(f"residence: {res_name}")
    if city:
        parts.append(str(city))
    area = _area(item)
    if area:
        parts.append(area)
    rent = _rent_euros(item)
    if rent:
        parts.append(rent)
    if address:
        parts.append(str(address))
    return " | ".join(str(p) for p in parts)


def item_id(item: dict) -> str:
    return str(item.get("id") or item.get("uid") or hash(json.dumps(item, sort_keys=True)))


def load_state(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        return set(json.loads(path.read_text(encoding="utf-8")).get("seen", []))
    except (json.JSONDecodeError, OSError):
        return set()


def save_state(path: Path, ids: set[str]) -> None:
    path.write_text(json.dumps({"seen": sorted(ids)}), encoding="utf-8")


def send_email(new_items: list[dict], label: str) -> None:
    user = os.environ.get("GMAIL_USER")
    password = os.environ.get("GMAIL_APP_PASSWORD")
    to_addr = os.environ.get("ALERT_TO") or user
    if not user or not password:
        raise SystemExit(
            "GMAIL_USER / GMAIL_APP_PASSWORD manquants : impossible d'envoyer l'email.\n"
            "Cree un 'mot de passe d'application' Google et renseigne le .env "
            "(ou utilise --dry-run pour tester sans envoyer)."
        )

    count = len(new_items)
    lines = [describe(it) for it in new_items]
    plural = "s" if count > 1 else ""
    subject = f"🏠 {count} logement{plural} CROUS dispo — {label}"
    text = (
        f"{count} nouveau{plural} logement{plural} disponible{plural} a {label} !\n\n"
        + "\n".join(f"  • {ln}" for ln in lines)
        + f"\n\nReserver vite : {SEARCH_PAGE}\n"
    )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    msg.set_content(text)

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=context, timeout=30) as smtp:
        smtp.login(user, password)
        smtp.send_message(msg)
    log(f"Email envoye a {to_addr} ({count} logement{plural}).")


def check_once(bounds: list[dict[str, float]], price_max: int, state_file: Path,
               label: str, dry_run: bool, occupation_modes: list[str]) -> int:
    """Une passe : renvoie le nombre de nouveaux logements detectes."""
    items = fetch_listings(bounds, price_max, occupation_modes)
    current = {item_id(it): it for it in items}
    previous = load_state(state_file)
    new_ids = [i for i in current if i not in previous]

    log(f"{len(items)} logement(s) dispo, dont {len(new_ids)} nouveau(x).")

    if new_ids:
        new_items = [current[i] for i in new_ids]
        for it in new_items:
            log(f"  NOUVEAU: {describe(it)}")
        if dry_run:
            log("(--dry-run : email non envoye)")
        else:
            send_email(new_items, label)

    # L'etat = ce qui est present maintenant. Si un logement disparait puis
    # revient, on re-notifie (comportement voulu pour ne rien rater).
    save_state(state_file, set(current))
    return len(new_ids)


def main() -> int:
    parser = argparse.ArgumentParser(description="Alerte logement CROUS")
    parser.add_argument("--once", action="store_true",
                        help="une seule verification puis sortie (pour cron/Task Scheduler)")
    parser.add_argument("--dry-run", action="store_true",
                        help="ne pas envoyer d'email, juste afficher")
    args = parser.parse_args()

    bounds = parse_bounds(os.environ.get("BOUNDS", DEFAULT_BOUNDS))
    price_max = int(os.environ.get("PRICE_MAX", "100000"))
    state_file = Path(os.environ.get("STATE_FILE", "state.json"))
    label = os.environ.get("SEARCH_LABEL", "Aix-en-Provence")
    poll = max(1, int(os.environ.get("POLL_MINUTES", "15")))
    # Type de logement : "alone" (individuel, defaut = ta recherche), "couple",
    # "house_sharing" (colocation), plusieurs separes par des virgules, ou vide = tout.
    occupation_modes = [m.strip() for m in os.environ.get("OCCUPATION_MODES", "alone").split(",") if m.strip()]

    if args.once:
        try:
            check_once(bounds, price_max, state_file, label, args.dry_run, occupation_modes)
        except Exception as exc:  # noqa: BLE001
            log(f"ERREUR: {exc}")
            return 1
        return 0

    log(f"Surveillance CROUS demarree ({label}, toutes les {poll} min). Ctrl+C pour arreter.")
    while True:
        try:
            check_once(bounds, price_max, state_file, label, args.dry_run, occupation_modes)
        except Exception as exc:  # noqa: BLE001
            log(f"ERREUR (nouvelle tentative dans {poll} min): {exc}")
        time.sleep(poll * 60)


if __name__ == "__main__":
    sys.exit(main())
