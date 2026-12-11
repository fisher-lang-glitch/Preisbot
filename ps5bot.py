#!/usr/bin/env python3
"""
PS5-Bot (eigenständig)
----------------------
Prüft alle PS5-Varianten (Disc, Digital, Pro, 2-Controller-Pakete, Spiel-Bundles)
auf Geizhals AT+DE und schickt eine Telegram-Nachricht, sobald eine Variante
unter dem Limit liegt (Standard: Limit = UVP).

Läuft über GitHub Actions (.github/workflows/ps5bot.yml), öfter als der Kartenbot.
Einstellungen: ps5_config.json  ·  Stand: ps5_state.json
Kauft nichts automatisch – meldet nur.
"""

import os
import sys
import time
from datetime import datetime, timezone

from preisbot import (telegram, seite_pruefen, laden, speichern, euro,
                      uvp_text, jetzt_wien, chat_id_finden, TOKEN, CHAT_ID)

BASIS = os.path.dirname(os.path.abspath(__file__))
CONFIG_DATEI = os.path.join(BASIS, "ps5_config.json")
STATUS_DATEI = os.path.join(BASIS, "ps5_state.json")
MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()  # normal | test | status

GRUPPEN = ("PS5 mit Laufwerk", "PS5 Digital", "PS5 Pro", "Bundles")


def main():
    if TOKEN and not CHAT_ID:
        chat_id_finden()
        return

    config = laden(CONFIG_DATEI, {})
    status = laden(STATUS_DATEI, {"artikel": {}, "letzte_zusammenfassung": ""})
    artikel = config.get("artikel", [])
    abstand = float(config.get("neu_melden_ab_euro_billiger", 10))
    std_stunde = int(config.get("tageszusammenfassung_um", 8))

    if MODUS == "test":
        telegram("✅ <b>PS5-Bot läuft!</b>\nDu bekommst eine Nachricht, sobald eine PS5 "
                 "(Disc, Digital, Pro oder Bundle) bei oder unter deinem Limit auftaucht.")

    treffer, zeilen, fehler = [], {g: [] for g in GRUPPEN}, []
    gebremst = 0
    for e in artikel:
        name, gruppe = e["name"], e.get("gruppe", "Bundles")
        alt = status["artikel"].get(e["url"], {})
        if gebremst >= 2:
            if alt.get("preis") is not None:
                zeilen[gruppe].append(f"• {name}: {euro(alt['preis'])}{uvp_text(alt['preis'], e.get('uvp'))} (vom letzten Lauf)")
            continue
        ergebnis = seite_pruefen(e)
        time.sleep(6)  # Geizhals schonen

        if ergebnis.get("gebremst"):
            gebremst += 1
            if gebremst == 1:
                fehler.append("• Geizhals hat gebremst – Rest kommt beim nächsten Lauf.")
            if alt.get("preis") is not None:
                zeilen[gruppe].append(f"• {name}: {euro(alt['preis'])}{uvp_text(alt['preis'], e.get('uvp'))} (vom letzten Lauf)")
            continue
        gebremst = 0

        if "fehler" in ergebnis:
            fehler.append(f"• {name}: {ergebnis['fehler']}")
            status["artikel"][e["url"]] = {**alt, "letzter_fehler": ergebnis["fehler"]}
            print(f"[!] {name}: {ergebnis['fehler']}")
            continue

        preis, lager = ergebnis["preis"], ergebnis["lagernd"]
        limit = float(e["max_preis"])
        lager_txt = {True: "lagernd", False: "nicht lagernd", None: "Lager unklar"}[lager]
        zeilen[gruppe].append(f"• {name}: <b>{euro(preis)}</b>{uvp_text(preis, e.get('uvp'))} (Limit {euro(limit)})")
        print(f"[ok] {name}: {preis} EUR, {lager_txt}")

        unter_limit = preis <= limit and lager is not False
        zuletzt = alt.get("gemeldet_preis")
        neu = zuletzt is None or preis <= zuletzt - abstand
        if unter_limit and neu:
            uvp_zeile = (f"UVP: {euro(e['uvp'])} ({(preis - e['uvp']) / e['uvp'] * 100:+.0f} %)\n"
                         if e.get("uvp") else "UVP: keine eigene (Paket/Bundle)\n")
            treffer.append(
                f"🎮🔥 <b>{name}</b>\n{euro(preis)} ({lager_txt}) – dein Limit: {euro(limit)}\n"
                f"{uvp_zeile}{e['url']}\n"
                "⚠️ Kann ein deutscher Shop oder Marktplatz-Händler sein – Lieferung nach AT und Händler prüfen.")
            gemeldet = preis
        elif not unter_limit:
            gemeldet = None
        else:
            gemeldet = zuletzt

        status["artikel"][e["url"]] = {
            "name": name, "preis": preis, "lagernd": lager, "gemeldet_preis": gemeldet,
            "zuletzt": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        }

    for t in treffer:
        telegram(t)

    _, stunde = jetzt_wien()
    heute = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if MODUS == "status" or (stunde >= std_stunde and status.get("letzte_zusammenfassung") != heute):
        kopf = ""
        for g in GRUPPEN:
            beste = None
            for e in artikel:
                if e.get("gruppe") != g:
                    continue
                p = status["artikel"].get(e["url"], {}).get("preis")
                if p is not None and (beste is None or p < beste[0]):
                    beste = (p, e)
            if beste:
                p, e = beste
                kopf += (f"🏆 {g}: <b>{euro(p)}</b>{uvp_text(p, e.get('uvp'))} – {e['name']}\n"
                         f"<a href=\"{e['url']}\">→ zum Angebot</a>\n")
        text = "🎮 <b>PS5-Bot – aktueller Stand</b>\n" + (kopf + "\n" if kopf else "")
        for g in GRUPPEN:
            if zeilen[g]:
                text += f"<b>{g}:</b>\n" + "\n".join(zeilen[g]) + "\n\n"
        text += "UVP seit 2.4.2026: Disc 649,99 € · Digital 599,99 € · Pro 899,99 €"
        if fehler:
            text += "\n\n⚠️ <b>Nicht lesbar:</b>\n" + "\n".join(fehler)
        telegram(text)
        if MODUS != "status":
            status["letzte_zusammenfassung"] = heute

    speichern(STATUS_DATEI, status)
    n = sum(len(v) for v in zeilen.values())
    print(f"Fertig: {n} Preise, {len(treffer)} Treffer, {len(fehler)} Fehler.")


if __name__ == "__main__":
    sys.exit(main())
