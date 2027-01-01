#!/usr/bin/env python3
"""
Tracker-Bot (Fitnessbänder)
---------------------------
Vergleicht die Geizhals-Preise (AT+DE, alle Farben) für Fitbit Air und Fitbit Edge
und schickt eine Telegram-Nachricht, sobald ein Band unter dem Limit liegt.
Jeden Morgen kommt eine kurze Übersicht.

Einstellungen: tracker_config.json  ·  Stand: tracker_state.json
Kauft nichts automatisch – meldet nur.

BOT_MODUS: normal | test | status (Übersicht jetzt schicken) | log (nur ins Log, kein Telegram)
"""

import os
import re
import sys
import time
from datetime import datetime, timezone

import requests

from preisbot import (telegram, preis_aus_html, zahl, laden, speichern, euro, uvp_text,
                      jetzt_wien, chat_id_finden, TOKEN, CHAT_ID, HEADERS, SPERR_WOERTER)

BASIS = os.path.dirname(os.path.abspath(__file__))
CONFIG_DATEI = os.path.join(BASIS, "tracker_config.json")
STATUS_DATEI = os.path.join(BASIS, "tracker_state.json")
MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()
MIN_ANTEIL_UVP = 0.5  # billiger als die halbe UVP ist fast immer Zubehör oder ein Lesefehler


def preis_lesen(html):
    """Günstigster Preis der Sammelseite: zuerst der Seitentitel ('ab € 98,00'), sonst JSON-LD."""
    m = re.search(r"<title>[^<]*?(?:ab|um)\s*€\s*([\d.]+,\d\d)", html, re.I)
    if m and zahl(m.group(1)):
        return zahl(m.group(1)), "titel"
    preis, _, quelle = preis_aus_html(html)
    return preis, quelle


def pruefen(e):
    r = None
    for versuch in range(2):
        try:
            r = requests.get(e["url"], headers=HEADERS, timeout=25)
        except requests.RequestException as ex:
            return {"fehler": f"nicht erreichbar ({ex.__class__.__name__})"}
        if r.status_code != 429:
            break
        if versuch == 0:
            time.sleep(30)
    html = r.text or ""
    if r.status_code == 429:
        return {"fehler": "Geizhals hat gebremst"}
    if r.status_code >= 400 or any(w in html.lower()[:20000] for w in SPERR_WOERTER):
        return {"fehler": f"nicht lesbar (HTTP {r.status_code})"}
    if e["muss_enthalten"].lower() not in html.lower():
        return {"fehler": f"Seite enthält '{e['muss_enthalten']}' nicht mehr (Link prüfen)"}
    preis, quelle = preis_lesen(html)
    if preis is None:
        return {"fehler": "kein Preis gefunden"}
    if preis < e["uvp"] * MIN_ANTEIL_UVP:
        return {"fehler": f"Preis {euro(preis)} unplausibel niedrig, nicht gemeldet"}
    return {"preis": preis, "quelle": quelle}


def soll_melden(preis, limit, zuletzt_gemeldet, abstand):
    """Melden, wenn im Limit und noch nicht (oder nur deutlich teurer) gemeldet."""
    return preis <= limit and (zuletzt_gemeldet is None or preis <= zuletzt_gemeldet - abstand)


def main():
    if TOKEN and not CHAT_ID:
        chat_id_finden()
        return 0
    config = laden(CONFIG_DATEI, {})
    status = laden(STATUS_DATEI, {"artikel": {}, "letzte_zusammenfassung": ""})
    artikel = [e for e in config.get("artikel", []) if e.get("aktiv", True)]
    abstand = float(config.get("neu_melden_ab_euro_billiger", 3))
    senden = print if MODUS == "log" else telegram

    if MODUS == "test":
        telegram("✅ <b>Tracker-Bot läuft!</b>\nDu bekommst eine Nachricht, sobald Fitbit Air "
                 "oder Edge unter deinem Limit liegt.")

    zeilen, gelesen = [], 0
    for i, e in enumerate(artikel):
        if i:
            time.sleep(6)  # Geizhals schonen
        alt = status["artikel"].get(e["url"], {})
        erg = pruefen(e)
        stern = "⭐ " if e.get("favorit") else ""
        link = f"<a href=\"{e['url']}\">👉</a>"
        if "fehler" in erg:
            print(f"[!] {e['name']}: {erg['fehler']}")
            status["artikel"][e["url"]] = {**alt, "name": e["name"], "letzter_fehler": erg["fehler"]}
            alter = f"zuletzt {euro(alt['preis'])}" if alt.get("preis") else "noch kein Preis"
            zeilen.append(f"{stern}{e['name']}: ⚠️ {erg['fehler']} ({alter}) {link}")
            continue
        gelesen += 1
        preis, limit = erg["preis"], float(e["max_preis"])
        bisher = alt.get("tiefstpreis")
        tief = min(preis, bisher) if bisher else preis
        print(f"[ok] {e['name']}: {preis} EUR (Quelle {erg['quelle']}), Limit {limit}, Tiefstpreis {tief}")

        gemeldet = alt.get("gemeldet_preis") if preis <= limit else None
        if soll_melden(preis, limit, gemeldet, abstand):
            rekord = "\n🏆 Niedrigster Preis, seit der Bot läuft" if bisher and preis < bisher else ""
            ok = senden(f"🔥 <b>{e['name']}</b>\n💰 <b>{euro(preis)}</b>{uvp_text(preis, e['uvp'])}\n"
                        f"🎯 Dein Limit: {euro(limit)}{rekord}\n"
                        f"<a href=\"{e['url']}\">👉 Zum Angebot</a>\n"
                        "ℹ️ Farbe, Versand und Lieferung nach AT prüfen. Nur Deutschland? → D-A-Packs Kiefersfelden")
            if ok:
                gemeldet = preis
        status["artikel"][e["url"]] = {
            "name": e["name"], "preis": preis, "tiefstpreis": tief, "gemeldet_preis": gemeldet,
            "zuletzt": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        }
        zeilen.append(f"{stern}{e['name']}\n   <b>{euro(preis)}</b>{uvp_text(preis, e['uvp'])}\n"
                      f"   Limit {euro(limit)} · Tiefstpreis {euro(tief)} {link}")

    sek, stunde = jetzt_wien()
    heute = datetime.fromtimestamp(sek, timezone.utc).strftime("%Y-%m-%d")
    faellig = (MODUS == "normal" and stunde >= int(config.get("tageszusammenfassung_um", 8))
               and status.get("letzte_zusammenfassung") != heute)
    if artikel and (MODUS in ("status", "log") or faellig):
        uhr = datetime.fromtimestamp(sek, timezone.utc).strftime("%d.%m. %H:%M")
        ok = senden(f"⌚ <b>Fitnessbänder · Stand {uhr}</b>\n\n" + "\n\n".join(zeilen))
        if faellig and ok:
            status["letzte_zusammenfassung"] = heute

    if MODUS != "log":
        speichern(STATUS_DATEI, status)
    print(f"Fertig: {gelesen} von {len(artikel)} Preisen gelesen.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
