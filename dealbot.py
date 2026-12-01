#!/usr/bin/env python3
"""
Wiederverkauf-Bot (Probelauf)
-----------------------------
Sucht Angebote, die man mit Gewinn weiterverkaufen koennte, und schreibt
jeden Treffer in die Tabelle deals.csv. Gute Treffer kommen per Telegram.

Zwei Quellen:
1. Beobachtungsliste (Geizhals): Der Bot merkt sich jeden Tag den
   niedrigsten Preis. Faellt der Preis deutlich unter den ueblichen Preis
   (Median der letzten 30 Tage), ist das ein moeglicher Deal.
2. Deal-Seiten (Preisjaeger.at, mydealz.de): Neue Deals werden mit den
   Suchwoertern der Beobachtungsliste verglichen.

Gewinn je Kanal:
  willhaben (Abholung): 0,95 x Marktwert - Einkauf - DE-Zuschlag
  eBay (Versand):       0,95 x Marktwert x (1 - Gebuehr) - 0,35 - Einkauf
                        - Versand - DE-Zuschlag

Laeuft gratis ueber GitHub Actions (.github/workflows/dealbot.yml).
Einstellungen: dealbot_config.json. Der 9070-Preis-Bot bleibt davon unberuehrt.
"""

import csv
import json
import os
import re
import statistics
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

BASIS = os.path.dirname(os.path.abspath(__file__))
CONFIG_DATEI = os.path.join(BASIS, "dealbot_config.json")
STATUS_DATEI = os.path.join(BASIS, "dealbot_state.json")
TABELLE = os.path.join(BASIS, "deals.csv")

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()  # normal | test | status
OHNE_NETZ = os.environ.get("DEALBOT_OFFLINE", "")  # nur fuer lokale Tests

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept-Language": "de-AT,de;q=0.9,en;q=0.6",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
SPERR_WOERTER = ("captcha", "robot check", "access denied", "are you a human",
                 "cf-chl", "just a moment")
CFG = {}
TITEL = "🛒 <b>Wiederverkauf-Bot</b>"
SPALTEN = ["zeit", "quelle", "kategorie", "produkt", "preis", "marktwert",
           "gewinn_willhaben", "gewinn_ebay", "marge_prozent", "telegram", "link"]


# ---------------------------------------------------------------- Hilfen
def euro(p):
    return f"{p:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def jetzt_wien():
    utc = datetime.now(timezone.utc)
    offset = 2 if 3 < utc.month < 11 else 1
    return utc + timedelta(hours=offset)


def laden(pfad, standard):
    try:
        with open(pfad, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return standard


def speichern(pfad, daten):
    with open(pfad, "w", encoding="utf-8") as f:
        json.dump(daten, f, ensure_ascii=False, indent=1)


def uvp_text(preis, uvp):
    """' · UVP 629,00 € (+35 %)' oder leer, wenn keine UVP bekannt."""
    if not uvp:
        return ""
    return f" · UVP {euro(uvp)} ({(preis - uvp) / uvp * 100:+.0f} %)"


def dez(x):
    """Zahl aus der eigenen Tabelle ('-12,50' -> -12.5)."""
    try:
        return float(str(x).replace(",", "."))
    except ValueError:
        return 0.0


def bester_gewinn(z):
    return max(dez(z["gewinn_willhaben"]), dez(z["gewinn_ebay"]))


def zahl(text, minimum=10, maximum=6000):
    """'849,00' / '1.049,90' / '52,81€' -> float"""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        wert = float(text)
    else:
        t = str(text).replace("\xa0", " ").replace("–", "")
        t = re.sub(r"[^\d,\.]", "", t)
        if not t:
            return None
        if "," in t and "." in t:
            if t.rfind(",") > t.rfind("."):
                t = t.replace(".", "").replace(",", ".")
            else:
                t = t.replace(",", "")
        elif "," in t:
            t = t.replace(",", ".") if len(t.split(",")[-1]) in (1, 2) else t.replace(",", "")
        try:
            wert = float(t)
        except ValueError:
            return None
    return wert if minimum <= wert <= maximum else None


# ---------------------------------------------------------------- Telegram
def telegram(text):
    if not TOKEN or not CHAT_ID:
        print("[Telegram aus] " + re.sub(r"<[^>]+>", "", text))
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage", data={
            "chat_id": CHAT_ID, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": "true"}, timeout=20)
        if r.status_code != 200:
            print(f"[Telegram] Fehler {r.status_code}: {r.text[:200]}")
        return r.status_code == 200
    except requests.RequestException as e:
        print(f"[Telegram] Fehler: {e}")
        return False


# ---------------------------------------------------------------- Geizhals lesen
def _jsonld(html):
    for m in re.finditer(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
                         html, re.S | re.I):
        roh = m.group(1).strip()
        try:
            yield json.loads(roh)
        except json.JSONDecodeError:
            # Geizhals packt mehrere Objekte ohne Liste hinein
            try:
                yield json.loads("[" + roh.rstrip(",") + "]")
            except json.JSONDecodeError:
                continue


def _objekte(d):
    if isinstance(d, list):
        for x in d:
            yield from _objekte(x)
    elif isinstance(d, dict):
        yield d
        for k in ("@graph", "offers", "itemListElement", "item"):
            if k in d:
                yield from _objekte(d[k])


def preis_aus_html(html):
    bester = None
    for block in _jsonld(html):
        for obj in _objekte(block):
            if "Offer" not in str(obj.get("@type", "")):
                continue
            kandidaten = [obj.get("lowPrice"), obj.get("price")]
            spec = obj.get("priceSpecification")
            if isinstance(spec, dict):
                kandidaten.append(spec.get("price"))
            for k in kandidaten:
                p = zahl(k)
                if p and (bester is None or p < bester):
                    bester = p
    if bester:
        return bester
    for muster in (
        r'itemprop=["\']price["\'][^>]*content=["\']([^"\']+)',
        r'property=["\'](?:product|og):price:amount["\'][^>]*content=["\']([^"\']+)',
        r'content=["\']([^"\']+)["\'][^>]*itemprop=["\']price["\']',
    ):
        m = re.search(muster, html, re.I)
        if m and zahl(m.group(1)):
            return zahl(m.group(1))
    return None


def seite_lesen(url, muss):
    """Liest eine Geizhals-Seite. Gibt (preis, fehler, war_429) zurueck."""
    for versuch in range(2):
        try:
            r = requests.get(url, headers=HEADERS, timeout=25)
        except requests.RequestException as e:
            return None, f"nicht erreichbar ({e.__class__.__name__})", False
        if r.status_code == 429 and versuch == 0:
            time.sleep(30)  # zu viele Anfragen: kurz warten, dann nochmal
            continue
        break
    html = r.text or ""
    if r.status_code in (403, 429, 503) or any(w in html.lower()[:20000] for w in SPERR_WOERTER):
        return None, f"blockiert (HTTP {r.status_code})", r.status_code == 429
    if r.status_code >= 400:
        return None, f"HTTP {r.status_code}", False
    if muss and muss.lower() not in html.lower():
        return None, f"Seite enthält '{muss}' nicht (Link prüfen)", False
    p = preis_aus_html(html)
    return (p, None, False) if p else (None, "kein Preis gefunden", False)


def geizhals_preis(eintrag, pause, sperre):
    """Bester Preis ueber alle Seiten eines Produkts.
    Gibt (preis, link, fehler) zurueck. sperre = Zaehler fuer 429 in Folge."""
    urls = eintrag.get("urls") or [eintrag["url"]]
    bester, link, fehler = None, None, []
    for u in urls:
        if sperre[0] >= 2:
            fehler.append("pausiert (Geizhals bremst)")
            break
        p, err, war_429 = seite_lesen(u, eintrag.get("muss_enthalten"))
        sperre[0] = sperre[0] + 1 if war_429 else 0
        time.sleep(pause)
        if err:
            fehler.append(err)
        elif bester is None or p < bester:
            bester, link = p, u
    if bester is None:
        return None, None, fehler[0] if fehler else "kein Preis"
    return bester, link, None


# ---------------------------------------------------------------- Deal-Seiten (RSS)
def rss_lesen(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=25)
        r.raise_for_status()
        wurzel = ET.fromstring(r.content)
    except Exception as e:  # noqa: BLE001
        return None, f"{e.__class__.__name__}"
    deals = []
    for item in wurzel.iter("item"):
        titel = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or link).strip()
        preis, haendler = None, ""
        for kind in item:
            if kind.tag.endswith("merchant"):
                preis = zahl(kind.get("price"))
                haendler = kind.get("name", "")
        if preis is None:  # Ersatz: Preis im Titel
            m = re.search(r"(\d[\d\.]*,\d{2}|\d+)\s?€", titel)
            preis = zahl(m.group(1)) if m else None
        deals.append({"titel": titel, "link": link, "guid": guid,
                      "preis": preis, "haendler": haendler})
    return deals, None


def passt(titel, eintrag):
    t = titel.lower()
    if not any(all(w in t for w in gruppe.lower().split("+"))
               for gruppe in eintrag.get("suchwoerter", [])):
        return False
    return not any(w.lower() in t for w in eintrag.get("ausschliessen", []))


# ---------------------------------------------------------------- Rechnen
def marktwert(eintrag, verlauf):
    """Median der Tagestiefstpreise der letzten Tage (ohne heute)."""
    heute = jetzt_wien().strftime("%Y-%m-%d")
    tage = int(CFG.get("vergleich_tage", 7))
    grenze = (jetzt_wien() - timedelta(days=tage)).strftime("%Y-%m-%d")
    werte = [p for d, p in verlauf.items() if grenze <= d < heute]
    if len(werte) >= 3:
        return statistics.median(werte), f"Median {len(werte)} Tage"
    if eintrag.get("marktwert"):
        return float(eintrag["marktwert"]), "fester Wert"
    return None, f"lernt noch ({len(werte)}/3 Tage)"


def gewinn(preis, mw, kat, cfg, de_shop):
    k = cfg["kategorien"].get(kat, {})
    abschlag = cfg.get("verkaufspreis_faktor", 0.95)
    # D-A-Packs je nach Paketgroesse (Wert in der Kategorie), sonst Standardwert
    de = k.get("d_a_packs_euro", cfg.get("d_a_packs_euro", 0)) if de_shop else 0
    # Versand vom Shop zu uns: Geizhals zeigt den Preis ohne Versandkosten
    ek = preis + k.get("einkauf_versand_euro", 0) + de
    willhaben = abschlag * mw - ek
    ebay = (abschlag * mw * (1 - k.get("ebay_gebuehr", 0.13)) - 0.35
            - ek - k.get("versand_euro", 7))
    return round(willhaben, 2), round(ebay, 2)


# ---------------------------------------------------------------- Tabelle
def zeile_schreiben(daten):
    neu = not os.path.exists(TABELLE)
    with open(TABELLE, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SPALTEN, delimiter=";")
        if neu:
            w.writeheader()
        w.writerow(daten)


def tabelle_lesen():
    try:
        with open(TABELLE, encoding="utf-8") as f:
            return list(csv.DictReader(f, delimiter=";"))
    except FileNotFoundError:
        return []


# ---------------------------------------------------------------- Ablauf
def treffer_pruefen(quelle, eintrag, preis, link, cfg, status, schluessel, zusatz=""):
    """Rechnet, loggt und meldet. Gibt True zurueck, wenn geloggt."""
    verlauf = status["verlauf"].get(eintrag["name"], {})
    mw, mw_info = marktwert(eintrag, verlauf)
    if zusatz:  # Deal von einer Deal-Seite: fuers Tagebuch merken, auch wenn er nichts taugt
        tag = status["tagebuch"].setdefault(jetzt_wien().strftime("%Y-%m-%d"), {})
        eintraege = tag.setdefault("deals", [])
        if mw is None:
            bewertung = "noch kein Vergleichspreis"
        else:
            g_w0, g_e0 = gewinn(preis, mw, eintrag["kategorie"], cfg, cfg.get("immer_de_zuschlag", True))
            bewertung = f"Gewinn ca. {euro(max(g_w0, g_e0))}"
        if len(eintraege) < 30:
            eintraege.append(f"{zusatz[:55]}: {euro(preis)} → {bewertung}")
    if mw is None or preis >= mw:
        return False
    if preis < mw * eintrag.get("mindestens_anteil", cfg.get("mindestens_anteil_vom_marktwert", 0.4)):
        print(f"   übersprungen (zu billig, wohl Zubehör): {zusatz or eintrag['name']}")
        return False
    de_shop = cfg.get("immer_de_zuschlag", True)
    g_w, g_e = gewinn(preis, mw, eintrag["kategorie"], cfg, de_shop)
    best = max(g_w, g_e)
    marge = best / preis * 100
    if best < cfg["loggen_ab_euro"] or marge < cfg["loggen_ab_prozent"]:
        return False

    alt = status["gemeldet"].get(schluessel)
    if alt is not None and preis > alt - cfg.get("neu_melden_ab_euro_billiger", 10):
        return False  # schon geloggt, nicht billiger geworden
    status["gemeldet"][schluessel] = preis

    melden = best >= cfg["telegram_ab_euro"]
    zeile_schreiben({
        "zeit": jetzt_wien().strftime("%Y-%m-%d %H:%M"), "quelle": quelle,
        "kategorie": eintrag["kategorie"], "produkt": zusatz or eintrag["name"],
        "preis": f"{preis:.2f}".replace(".", ","), "marktwert": f"{mw:.2f}".replace(".", ","),
        "gewinn_willhaben": f"{g_w:.2f}".replace(".", ","),
        "gewinn_ebay": f"{g_e:.2f}".replace(".", ","),
        "marge_prozent": f"{marge:.0f}", "telegram": "ja" if melden else "nein", "link": link})
    print(f"   TREFFER: {zusatz or eintrag['name']} {preis} € (Marktwert {mw:.0f}) "
          f"-> willhaben {g_w:+.0f} €, eBay {g_e:+.0f} €")
    if melden:
        kanal = "willhaben (Abholung)" if g_w >= g_e else "eBay (Versand)"
        telegram(
            f"{TITEL}\n🔥 <b>{zusatz or eintrag['name']}</b>\n"
            f"Einkauf: <b>{euro(preis)}</b> ({quelle})\n"
            f"Üblicher Preis: {euro(mw)} ({mw_info})\n"
            + (f"UVP: {euro(eintrag['uvp'])}\n" if eintrag.get("uvp") else "") +
            f"Gewinn ca.: willhaben {euro(g_w)} · eBay {euro(g_e)}\n"
            f"Besser über: {kanal}\n{link}\n"
            + ("Geizhals zeigt AT- und DE-Shops – vor dem Kauf prüfen, ob er nach AT liefert "
               "(sonst über D-A-Packs).\n" if quelle == "Geizhals" else "") + "\n"
            f"⚠️ Nur ein Hinweis, nichts kaufen ohne Gegencheck "
            f"(Shop seriös? Liefert nach AT? Wirklich neu/OVP?).")
    return True


def main():
    cfg = laden(CONFIG_DATEI, {})
    CFG.update(cfg)
    status = laden(STATUS_DATEI, {})
    status.setdefault("verlauf", {})
    status.setdefault("gemeldet", {})
    status.setdefault("gesehen", [])
    status.setdefault("letzte_tagesmeldung", "")
    status.setdefault("letzte_wochenmeldung", "")
    status.setdefault("tagebuch", {})
    status.setdefault("letzter_abendbericht", "")
    for d in sorted(status["tagebuch"])[:-7]:  # Tagebuch nur 7 Tage
        del status["tagebuch"][d]
    liste = cfg.get("beobachtungsliste", [])
    heute = jetzt_wien().strftime("%Y-%m-%d")

    if MODUS == "test":
        telegram(f"{TITEL}\n✅ Läuft! Ich beobachte {len(liste)} Produkte und die "
                 f"Deal-Seiten. Gute Treffer (ab {cfg['telegram_ab_euro']} € Gewinn) "
                 f"schicke ich hierher, alles ab {cfg['loggen_ab_euro']} € kommt in deals.csv.")

    zeilen, fehler, geloggt = [], [], 0

    # 1) Beobachtungsliste: pro Lauf nur ein Teil der Seiten (reihum),
    #    damit Geizhals nicht bremst. Jedes Produkt kommt so etwa stuendlich dran.
    budget = int(cfg.get("seiten_pro_lauf", 10))
    pause = float(cfg.get("pause_sekunden", 8))
    je_produkt = status.setdefault("zeile_je_produkt", {})
    fehler_je = status.setdefault("fehler_je_produkt", {})
    namen = [e["name"] for e in liste]
    for n in list(je_produkt):
        if n not in namen:
            del je_produkt[n]
    for n in list(fehler_je):
        if n not in namen:
            del fehler_je[n]
    start = status.get("naechstes_produkt", 0) % max(len(liste), 1)
    sperre = [0]
    geprueft = 0
    i = 0
    while i < len(liste) and budget > 0 and sperre[0] < 2:
        e = liste[(start + i) % len(liste)]
        i += 1
        urls = e.get("urls") or ([e["url"]] if e.get("url") else [])
        if not urls:
            continue
        budget -= len(urls)
        geprueft += 1
        if OHNE_NETZ:
            preis, link, err = e.get("_testpreis"), urls[0], None
        else:
            preis, link, err = geizhals_preis(e, pause, sperre)
        if err:
            if "pausiert" not in err:
                fehler_je[e["name"]] = err
            print(f"[!] {e['name']}: {err}")
            if sperre[0] >= 2:
                geprueft -= 1  # nochmal dran beim naechsten Lauf
            continue
        fehler_je.pop(e["name"], None)
        verlauf = status["verlauf"].setdefault(e["name"], {})
        mw, mw_info = marktwert(e, verlauf)  # vor dem Eintragen von heute
        frueher = [d for d in sorted(verlauf) if d < heute]
        diff = ""
        if frueher:
            delta = preis - verlauf[frueher[-1]]
            diff = " ±0" if abs(delta) < 0.5 else f" {'▲' if delta > 0 else '▼'}{euro(abs(delta))}"
        verlauf[heute] = min(preis, verlauf.get(heute, preis))
        for d in sorted(verlauf)[:-45]:  # nur 45 Tage aufheben
            del verlauf[d]
        txt = f"{euro(mw)} üblich" if mw else mw_info
        uhr = jetzt_wien().strftime("%H:%M")
        je_produkt[e["name"]] = f"• {e['name']}: <b>{euro(preis)}</b>{diff}{uvp_text(preis, e.get('uvp'))} ({txt}, {uhr})"
        print(f"[ok] {e['name']}: {preis} € ({txt})")
        if treffer_pruefen("Geizhals", e, preis, link, cfg, status, "gh:" + e["name"]):
            geloggt += 1
    status["naechstes_produkt"] = (start + geprueft) % max(len(liste), 1)
    if sperre[0] >= 2:
        print("Geizhals bremst – Rest kommt beim nächsten Lauf dran.")

    zeilen = [je_produkt.get(n, f"• {n}: noch nicht gelesen") for n in namen]
    fehler = [f"• {n}: {fehler_je[n]}" for n in namen if n in fehler_je] + fehler

    # 2) Deal-Seiten
    gesehen = set(status["gesehen"])
    for feed in cfg.get("deal_feeds", []):
        if OHNE_NETZ:
            deals, err = cfg.get("_testdeals", []), None
        else:
            deals, err = rss_lesen(feed)
        if err:
            fehler.append(f"• Feed {feed.split('/')[2]}: {err}")
            print(f"[!] Feed {feed}: {err}")
            continue
        print(f"[ok] Feed {feed}: {len(deals)} Deals")
        for d in deals:
            if d["guid"] in gesehen or d["preis"] is None:
                continue
            gesehen.add(d["guid"])
            tag = status["tagebuch"].setdefault(heute, {})
            tag["feed_neu"] = tag.get("feed_neu", 0) + 1
            for e in liste:
                if passt(d["titel"], e):
                    quelle = feed.split("/")[2].replace("www.", "")
                    if treffer_pruefen(quelle, e, d["preis"], d["link"], cfg, status,
                                       "rss:" + d["guid"], zusatz=d["titel"][:90]):
                        geloggt += 1
                    break
    status["gesehen"] = list(gesehen)[-800:]

    # 3) Zusammenfassungen
    jetzt = jetzt_wien()
    abend = cfg.get("abendbericht_um")
    if (abend is not None and MODUS != "status" and jetzt.hour == abend
            and status["letzter_abendbericht"] != heute):
        status["letzter_abendbericht"] = heute
        tag = status["tagebuch"].get(heute, {})
        heute_geloggt = [z for z in tabelle_lesen() if z["zeit"][:10] == heute]
        text = (f"{TITEL} – Tagesbericht\n"
                f"<b>Preise jetzt</b> (▲▼ = seit gestern):\n" + "\n".join(zeilen))
        text += (f"\n\n<b>Deal-Seiten heute:</b> {tag.get('feed_neu', 0)} neue Deals gelesen, "
                 f"{len(tag.get('deals', []))} passten zu unserer Liste")
        if tag.get("deals"):
            text += ":\n" + "\n".join(f"• {x}" for x in tag["deals"][-8:])
        text += f"\n\n<b>In der Tabelle heute:</b> {len(heute_geloggt)} Treffer"
        if fehler:
            text += "\n\n⚠️ <b>Probleme:</b>\n" + "\n".join(fehler[:6])
        telegram(text)
    if MODUS == "status":
        text = f"{TITEL} – aktueller Stand\n" + ("\n".join(zeilen) or "Keine Preise gelesen.")
        if fehler:
            text += "\n\n⚠️ <b>Probleme:</b>\n" + "\n".join(fehler)
        telegram(text)
    elif jetzt.hour == cfg.get("tagesmeldung_um", 8) and status["letzte_tagesmeldung"] != heute:
        status["letzte_tagesmeldung"] = heute
        gestern = (jetzt - timedelta(days=1)).strftime("%Y-%m-%d")
        neu = [z for z in tabelle_lesen() if z["zeit"][:10] in (gestern, heute)]
        if neu:
            top = sorted(neu, key=lambda z: -bester_gewinn(z))[:5]
            text = (f"{TITEL} – letzte 24 Stunden\n{len(neu)} mögliche Deals in der Tabelle. "
                    f"Die besten:\n" + "\n".join(
                        f"• {z['produkt'][:60]}: {z['preis']} € → ca. {euro(bester_gewinn(z))} Gewinn"
                        for z in top))
            telegram(text)
        if fehler and len(fehler) >= max(3, len(liste) // 2):
            telegram(f"{TITEL}\n⚠️ Viele Seiten nicht lesbar:\n" + "\n".join(fehler[:10]))
    if (jetzt.weekday() == 0 and jetzt.hour == cfg.get("tagesmeldung_um", 8)
            and status["letzte_wochenmeldung"] != heute and MODUS != "status"):
        status["letzte_wochenmeldung"] = heute
        woche = (jetzt - timedelta(days=7)).strftime("%Y-%m-%d")
        alle = [z for z in tabelle_lesen() if z["zeit"][:10] >= woche]
        je_kat = {}
        for z in alle:
            b = bester_gewinn(z)
            k = je_kat.setdefault(z["kategorie"], [0, 0.0])
            k[0] += 1
            k[1] += b
        text = f"{TITEL} – Wochenbilanz (Probelauf)\n"
        if je_kat:
            text += "\n".join(f"• {k}: {n} Deals, zusammen ca. {euro(s)} möglicher Gewinn"
                              for k, (n, s) in sorted(je_kat.items(), key=lambda x: -x[1][1]))
            text += ("\n\nDas zeigt, wie oft sich etwas wiederholt. Ob es real klappt, "
                     "sehen wir erst beim Echttest mit 3–5 Stück.")
        else:
            text += "Diese Woche nichts über der Schwelle gefunden."
        telegram(text)

    speichern(STATUS_DATEI, status)
    print(f"Fertig: {len(zeilen)} Preise, {geloggt} neue Treffer, {len(fehler)} Probleme.")


if __name__ == "__main__":
    sys.exit(main())

