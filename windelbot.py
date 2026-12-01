"""Windel-Bot: beobachtet Rascals Premium Windeln Gr. 5 bei dm.at und dm.de.

- liest die Preise ueber die Produktsuche von dm (JSON)
- rechnet alles auf den Preis pro Windel um
- baut sich selbst einen Preisverlauf auf (dm hat keine oeffentliche Preishistorie)
- meldet sich bei Telegram, wenn
    * der Stueckpreis unter den bisher ueblichen Preis faellt (Angebot),
    * ein Produkt wieder lieferbar wird (z. B. die Monatsbox),
    * modus=status (Uebersicht sofort)
  und jeden Montag mit einer kurzen Wochenuebersicht.
"""
import json
import os
import re
import statistics
import sys
import time

import requests

from dealbot import euro, jetzt_wien, laden, speichern, telegram

CONFIG = "windel_config.json"
STATE = "windel_state.json"
MODUS = os.environ.get("BOT_MODUS", "normal")

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "de-AT,de;q=0.9",
}

SUCH_URLS = [
    "https://product-search.services.dmtech.com/{land}/search?query={q}&pageSize=40&currentPage=0",
    "https://product-search.services.dmtech.com/{land}/search/static?query={q}&pageSize=40&currentPage=0&searchType=product",
]


def _produkte(obj):
    """Sucht in beliebigem JSON alle Objekte, die wie ein dm-Produkt aussehen."""
    gefunden = []
    if isinstance(obj, dict):
        if ("gtin" in obj or "dan" in obj) and isinstance(obj.get("title"), str):
            gefunden.append(obj)
            return gefunden
        for v in obj.values():
            gefunden += _produkte(v)
    elif isinstance(obj, list):
        for v in obj:
            gefunden += _produkte(v)
    return gefunden


def _preis(p):
    try:
        return float(p["tileData"]["price"]["price"]["current"]["value"].replace("€", "").replace(",", ".").strip())
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    pr = p.get("price")
    for kandidat in (pr, (pr or {}).get("value") if isinstance(pr, dict) else None,
                     (pr or {}).get("current") if isinstance(pr, dict) else None,
                     p.get("priceValue")):
        if isinstance(kandidat, (int, float)):
            return float(kandidat)
        if isinstance(kandidat, dict):
            for k in ("value", "amount", "current"):
                if isinstance(kandidat.get(k), (int, float)):
                    return float(kandidat[k])
        if isinstance(kandidat, str):
            m = re.search(r"\d+[.,]\d{2}", kandidat)
            if m:
                return float(m.group(0).replace(",", "."))
    for k in ("priceLocalized", "formattedPrice"):
        if isinstance(p.get(k), str):
            m = re.search(r"\d+[.,]\d{2}", p[k])
            if m:
                return float(m.group(0).replace(",", "."))
    return None


def _lieferbar(p):
    text = json.dumps(p, ensure_ascii=False).lower()
    if '"purchasable": false' in text or "nicht lieferbar" in text or '"isonlineavailable": false' in text:
        return False
    return True


def dm_suche(land, query, debug):
    letzte_fehler = []
    for vorlage in SUCH_URLS:
        url = vorlage.format(land=land, q=requests.utils.quote(query))
        try:
            r = requests.get(url, headers=HEADERS, timeout=25)
        except requests.RequestException as e:
            letzte_fehler.append(f"{type(e).__name__}")
            continue
        if r.status_code != 200:
            letzte_fehler.append(f"HTTP {r.status_code}")
            continue
        try:
            daten = r.json()
        except ValueError:
            letzte_fehler.append("kein JSON")
            continue
        prod = _produkte(daten)
        if debug and prod:
            print(f"  [{land}] {len(prod)} Treffer")
        if prod:
            return prod, None
        letzte_fehler.append("keine Produkte im JSON")
    return [], ", ".join(letzte_fehler) or "unbekannt"


def stueckzahl(p, titel):
    for k in ("netQuantityContent", "contentQuantity"):
        if isinstance(p.get(k), (int, float)) and p[k] > 1:
            return int(p[k])
    m = re.search(r"(\d+)\s*St", titel)
    return int(m.group(1)) if m else None


def main():
    cfg = laden(CONFIG, {})
    state = laden(STATE, {"verlauf": {}, "lieferbar": {}, "letzte_meldung": {}, "wochenbericht": ""})
    heute = jetzt_wien().strftime("%Y-%m-%d")
    debug = MODUS in ("status", "test")

    zeilen, meldungen, fehler = [], [], []
    for land in cfg["laender"]:
        prod, err = dm_suche(land, cfg["suche"], debug)
        if err:
            fehler.append(f"dm.{land}: {err}")
            continue
        for p in prod:
            titel = str(p.get("title") or p.get("name") or "")
            marke = str(p.get("brandName") or p.get("brand") or "")
            voll = f"{marke} {titel}"
            if not all(w.lower() in voll.lower() for w in cfg["muss_enthalten"]):
                continue
            if any(w.lower() in voll.lower() for w in cfg["ausschliessen"]):
                continue
            preis = _preis(p)
            stueck = stueckzahl(p, voll)
            if not preis or not stueck:
                print(f"  ueberspringe (Preis/Stueck fehlt): {voll}")
                continue
            je = preis / stueck
            ok = _lieferbar(p)
            schl = f"{land}|{p.get('dan') or p.get('gtin')}"
            name = f"dm.{land}: {titel.replace('Windeln Premium ', '')}".strip()
            print(f"  {name}: {preis:.2f} € / {stueck} St = {je:.3f} €/St, lieferbar={ok}")

            verlauf = state["verlauf"].setdefault(schl, {"name": name, "tage": {}})
            verlauf["name"] = name
            alt = [v for d, v in sorted(verlauf["tage"].items()) if d != heute]
            tag = verlauf["tage"].get(heute)
            verlauf["tage"][heute] = round(min(je, tag) if tag else je, 4)

            ueblich = statistics.median(alt[-30:]) if len(alt) >= 3 else None
            tiefst = min(alt) if alt else None
            info = f"{euro(preis)} für {stueck} St = {je:.3f} €/Windel"
            if ueblich:
                diff = (je / ueblich - 1) * 100
                info += f" (üblich {ueblich:.3f} €, {diff:+.0f} %)"
            alt_preis = (((p.get("tileData") or {}).get("price") or {}).get("price") or {})
            alt_preis = {k: v for k, v in alt_preis.items() if k != "current"}
            if alt_preis:
                info += f" – 🏷️ dm-Aktion ({json.dumps(alt_preis, ensure_ascii=False)[:80]})"
                if ok and not state["letzte_meldung"].get(schl + "|aktion"):
                    meldungen.append(f"🏷️ dm zeigt einen Aktionspreis: {name}\n   {info}")
                    state["letzte_meldung"][schl + "|aktion"] = je
            else:
                state["letzte_meldung"].pop(schl + "|aktion", None)
            if not ok:
                info += " – ❌ nicht lieferbar"
            zeilen.append((je, f"• {name}\n   {info}"))

            war_ok = state["lieferbar"].get(schl)
            if ok and war_ok is False:
                meldungen.append(f"✅ Wieder lieferbar: {name}\n   {info}")
            state["lieferbar"][schl] = ok

            if ok and ueblich and je <= ueblich * (1 - cfg["angebot_ab_prozent"] / 100):
                letzte = state["letzte_meldung"].get(schl)
                if not letzte or je < letzte - 0.005:
                    meldungen.append(f"🔥 Angebot: {name}\n   {info}"
                                     + (f"\n   Bisheriger Tiefstwert: {tiefst:.3f} €/Windel" if tiefst else ""))
                    state["letzte_meldung"][schl] = je
            elif ueblich and je > ueblich * 0.98:
                state["letzte_meldung"].pop(schl, None)

    zeilen.sort()
    kopf = "🧷 Windel-Bot – Rascals Premium Gr. 5"
    bewertung = cfg.get("_einordnung", "")

    if meldungen:
        telegram(kopf + "\n\n" + "\n\n".join(meldungen))

    montag = jetzt_wien().weekday() == 0 and state.get("wochenbericht") != heute and jetzt_wien().hour >= 8
    if MODUS in ("status", "test") or montag:
        text = kopf + "\n\n" + ("\n".join(z for _, z in zeilen) or "Keine Preise gelesen.")
        if zeilen:
            text += f"\n\n👉 Am günstigsten: {zeilen[0][1].split(chr(10))[0][2:]}"
        if bewertung:
            text += "\n\n" + bewertung
        if fehler:
            text += "\n\n⚠️ Nicht lesbar:\n" + "\n".join(f"• {f}" for f in fehler)
        telegram(text)
        if montag:
            state["wochenbericht"] = heute

    if fehler:
        print("Fehler:", fehler)
    speichern(STATE, state)


if __name__ == "__main__":
    main()
