#!/usr/bin/env python3
"""
Preis-Bot fuer Grafikkarten (RX 9070 / RX 9070 XT)
---------------------------------------------------
Prueft regelmaessig Produktseiten (Geizhals, Shops) und schickt eine
Telegram-Nachricht, sobald eine Karte unter deinem Wunschpreis liegt.

Laeuft gratis ueber GitHub Actions (siehe .github/workflows/preisbot.yml).
Einstellungen: Datei config.json (Wunschpreise und Links).
"""

import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import requests

BASIS = os.path.dirname(os.path.abspath(__file__))
CONFIG_DATEI = os.path.join(BASIS, "config.json")
STATUS_DATEI = os.path.join(BASIS, "state.json")

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()  # normal | test | status

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept-Language": "de-AT,de;q=0.9,en;q=0.6",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

SPERR_WOERTER = ("captcha", "robot check", "access denied", "are you a human",
                 "prüfung 🤖", "cf-chl", "just a moment")


# ---------------------------------------------------------------- Telegram
def telegram(text):
    if not TOKEN:
        print("[Telegram] Kein TELEGRAM_TOKEN gesetzt. Nachricht waere:\n" + text)
        return False
    if not CHAT_ID:
        print("[Telegram] Kein TELEGRAM_CHAT_ID gesetzt.")
        return False
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }, timeout=20)
        if r.status_code != 200:
            print(f"[Telegram] Fehler {r.status_code}: {r.text[:300]}")
            return False
        return True
    except requests.RequestException as e:
        print(f"[Telegram] Fehler: {e}")
        return False


def chat_id_finden():
    """Wenn noch keine Chat-ID gesetzt ist: aus den letzten Nachrichten an
    den Bot herausfinden und dem Nutzer direkt schicken."""
    if not TOKEN:
        print("Erst TELEGRAM_TOKEN als Secret eintragen (siehe ANLEITUNG).")
        return
    try:
        r = requests.get(f"https://api.telegram.org/bot{TOKEN}/getUpdates", timeout=20)
        daten = r.json()
    except Exception as e:  # noqa: BLE001
        print(f"getUpdates fehlgeschlagen: {e}")
        return
    ids = []
    for upd in daten.get("result", []):
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = msg.get("chat", {})
        if chat.get("id") and chat["id"] not in ids:
            ids.append(chat["id"])
    if not ids:
        print("Keine Nachricht gefunden. Schreib deinem Bot in Telegram zuerst "
              "irgendwas (z. B. 'hallo') und starte den Workflow dann nochmal.")
        return
    for cid in ids:
        requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage", data={
            "chat_id": cid,
            "text": (f"Deine Chat-ID ist: {cid}\n\nTrag sie auf GitHub als Secret "
                     f"TELEGRAM_CHAT_ID ein. Danach laeuft der Preis-Bot."),
        }, timeout=20)
        print(f"Chat-ID gefunden und per Telegram geschickt: {cid}")


# ---------------------------------------------------------------- Preise lesen
def zahl(text):
    """'849,00' / '849.00' / '1.049,90' / '€ 849,–' -> float"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    t = str(text).replace("\xa0", " ").replace("–", "").replace("-", "").strip()
    t = re.sub(r"[^\d,\.]", "", t)
    if not t:
        return None
    if "," in t and "." in t:
        # deutsches Format 1.049,90 oder englisches 1,049.90
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        teile = t.split(",")
        t = t.replace(",", ".") if len(teile[-1]) in (1, 2) else t.replace(",", "")
    try:
        wert = float(t)
    except ValueError:
        return None
    return wert if 50 <= wert <= 5000 else None


def _jsonld_bloecke(html):
    for m in re.finditer(
            r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            html, re.S | re.I):
        roh = m.group(1).strip()
        try:
            yield json.loads(roh)
        except json.JSONDecodeError:
            # manche Shops packen mehrere Objekte ohne Liste hinein
            try:
                yield json.loads("[" + roh.rstrip(",") + "]")
            except json.JSONDecodeError:
                continue


def _alle_objekte(daten):
    if isinstance(daten, list):
        for x in daten:
            yield from _alle_objekte(x)
    elif isinstance(daten, dict):
        yield daten
        for k in ("@graph", "offers", "itemListElement", "item"):
            if k in daten:
                yield from _alle_objekte(daten[k])


def preis_aus_html(html):
    """Gibt (preis, lagernd, quelle) zurueck. lagernd = True/False/None."""
    bester = None
    lager = None
    for block in _jsonld_bloecke(html):
        for obj in _alle_objekte(block):
            typ = str(obj.get("@type", ""))
            if "Offer" not in typ:
                continue
            kandidaten = [obj.get("lowPrice"), obj.get("price")]
            spec = obj.get("priceSpecification")
            if isinstance(spec, dict):
                kandidaten.append(spec.get("price"))
            for k in kandidaten:
                p = zahl(k)
                if p and (bester is None or p < bester):
                    bester = p
                    verf = str(obj.get("availability", "")).lower()
                    if verf:
                        lager = ("instock" in verf or "limitedavailability" in verf
                                 or "instoreonly" in verf)
    if bester:
        return bester, lager, "json-ld"

    # Ersatz: Meta-Tags
    for muster in (
        r'itemprop=["\']price["\'][^>]*content=["\']([^"\']+)',
        r'property=["\'](?:product|og):price:amount["\'][^>]*content=["\']([^"\']+)',
        r'content=["\']([^"\']+)["\'][^>]*itemprop=["\']price["\']',
    ):
        m = re.search(muster, html, re.I)
        if m and zahl(m.group(1)):
            return zahl(m.group(1)), None, "meta"
    return None, None, None


def lager_aus_text(html):
    t = html.lower()
    if any(w in t for w in ("nicht lieferbar", "derzeit nicht verfügbar",
                            "ausverkauft", "nicht mehr verfügbar",
                            "currently unavailable", "nicht auf lager")):
        return False
    if any(w in t for w in ("sofort lieferbar", "auf lager", "lagernd",
                            "in stock", "abholbereit")):
        return True
    return None


def seite_pruefen(eintrag):
    url = eintrag["url"]
    for versuch in range(2):
        try:
            r = requests.get(url, headers=HEADERS, timeout=25)
        except requests.RequestException as e:
            return {"fehler": f"nicht erreichbar ({e.__class__.__name__})"}
        if r.status_code == 429 and versuch == 0:
            time.sleep(30)  # Geizhals bremst: kurz warten, dann nochmal
            continue
        break
    if r.status_code == 429:
        return {"fehler": "gebremst", "gebremst": True}
    html = r.text or ""
    if r.status_code in (403, 429, 503) or any(w in html.lower()[:20000] for w in SPERR_WOERTER):
        return {"fehler": f"vom Shop blockiert (HTTP {r.status_code})"}
    if r.status_code >= 400:
        return {"fehler": f"HTTP {r.status_code}"}
    muss = eintrag.get("muss_enthalten")
    if muss and muss.lower() not in html.lower():
        return {"fehler": f"Seite enthaelt '{muss}' nicht mehr (Link pruefen)"}
    preis, lager, quelle = preis_aus_html(html)
    # Geizhals listet viele Shops auf einer Seite -> Lagertext dort nicht eindeutig
    if lager is None and "geizhals." not in url:
        lager = lager_aus_text(html)
    if preis is None:
        return {"fehler": "kein Preis gefunden"}
    return {"preis": preis, "lagernd": lager, "quelle": quelle}


# ---------------------------------------------------------------- Ablauf
def laden(pfad, standard):
    try:
        with open(pfad, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return standard


def speichern(pfad, daten):
    with open(pfad, "w", encoding="utf-8") as f:
        json.dump(daten, f, ensure_ascii=False, indent=2)


def uvp_text(preis, uvp):
    """' · UVP 629,00 € (+35 %)' oder leer, wenn keine UVP bekannt."""
    if not uvp:
        return ""
    diff = (preis - uvp) / uvp * 100
    return f" · UVP {euro(uvp)} ({diff:+.0f} %)"


def euro(p):
    return f"{p:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def jetzt_wien():
    # Wien = UTC+1 (Winter) bzw. UTC+2 (Sommer); fuer die Tageszusammenfassung reicht das
    utc = datetime.now(timezone.utc)
    offset = 2 if 3 < utc.month < 11 else 1
    return utc.timestamp() + offset * 3600, (utc.hour + offset) % 24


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
        telegram("✅ <b>Preis-Bot läuft!</b>\nDu bekommst ab jetzt eine Nachricht, "
                 "sobald eine Karte unter deinem Wunschpreis auftaucht.")

    treffer, zeilen, fehler = [], [], []
    gebremst = 0
    for e in artikel:
        name = e["name"]
        if gebremst >= 2:
            # Geizhals bremst: Rest nicht abfragen, beim naechsten Lauf wieder
            alt = status["artikel"].get(e["url"], {})
            if alt.get("preis") is not None:
                zeilen.append(f"• {name}: {euro(alt['preis'])}{uvp_text(alt['preis'], e.get('uvp'))} (vom letzten Lauf)")
            continue
        ergebnis = seite_pruefen(e)
        alt = status["artikel"].get(e["url"], {})
        time.sleep(8)  # Geizhals schonen

        if ergebnis.get("gebremst"):
            gebremst += 1
            if gebremst == 1:
                fehler.append("• Geizhals hat gebremst – einige Preise sind vom letzten Lauf, der Rest kommt beim nächsten Lauf.")
            if alt.get("preis") is not None:
                zeilen.append(f"• {name}: {euro(alt['preis'])}{uvp_text(alt['preis'], e.get('uvp'))} (vom letzten Lauf)")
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
        zeilen.append(f"• {name}: <b>{euro(preis)}</b>{uvp_text(preis, e.get('uvp'))} ({lager_txt}, Limit {euro(limit)})")
        print(f"[ok] {name}: {preis} EUR, {lager_txt}")

        unter_limit = preis <= limit and lager is not False
        zuletzt_gemeldet = alt.get("gemeldet_preis")
        neu = (zuletzt_gemeldet is None) or (preis <= zuletzt_gemeldet - abstand)
        if unter_limit and neu:
            hinweis = ""
            if "hloc=de" in e["url"]:
                hinweis = "\n⚠️ Kann ein deutscher Shop sein – vor dem Kauf prüfen, ob er nach Österreich liefert."
            treffer.append(
                f"🔥 <b>{name}</b>\n{euro(preis)} ({lager_txt}) – dein Limit: {euro(limit)}\n"
                + (f"UVP: {euro(e['uvp'])} ({(preis - e['uvp']) / e['uvp'] * 100:+.0f} %)\n" if e.get("uvp") else "") +
                f"{e['url']}{hinweis}")
            gemeldet = preis
        elif not unter_limit:
            gemeldet = None  # wieder ueber Limit -> beim naechsten Absinken neu melden
        else:
            gemeldet = zuletzt_gemeldet

        status["artikel"][e["url"]] = {
            "name": name, "preis": preis, "lagernd": lager,
            "gemeldet_preis": gemeldet,
            "zuletzt": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        }

    for t in treffer:
        telegram(t)

    # einmal am Tag ein Lebenszeichen mit allen Preisen
    _, stunde = jetzt_wien()
    heute = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if MODUS == "status" or (stunde >= std_stunde and status.get("letzte_zusammenfassung") != heute):
        # Die jeweils guenstigste Karte pro Variante ganz oben
        beste = {}
        for e in config["artikel"]:
            p = status["artikel"].get(e["url"], {}).get("preis")
            if p is None:
                continue
            v = "RX 9070 XT" if "XT" in e.get("muss_enthalten", "") else "RX 9070"
            if v not in beste or p < beste[v][0]:
                beste[v] = (p, e)
        kopf = ""
        for v in ("RX 9070", "RX 9070 XT"):
            if v in beste:
                p, e = beste[v]
                hersteller = e["name"].split("–")[-1].split("(")[0].replace("alle", "").replace("-Modelle", "").strip()
                kopf += (f"🏆 Günstigste {v}: <b>{euro(p)}</b>{uvp_text(p, e.get('uvp'))} – {hersteller}\n"
                         f"<a href=\"{e['url']}\">→ zum Angebot</a>\n")
        text = ("📋 <b>Preis-Bot – aktueller Stand</b>\n" + (kopf + "\n" if kopf else "")
                + "<b>Alle Preise:</b>\n" + ("\n".join(zeilen) or "Keine Preise gelesen."))
        if fehler:
            text += "\n\n⚠️ <b>Nicht lesbar:</b>\n" + "\n".join(fehler)
        telegram(text)
        if MODUS != "status":
            status["letzte_zusammenfassung"] = heute

    speichern(STATUS_DATEI, status)
    print(f"Fertig: {len(zeilen)} Preise gelesen, {len(treffer)} Treffer, {len(fehler)} Fehler.")


if __name__ == "__main__":
    sys.exit(main())
