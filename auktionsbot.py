"""Auktions-Bot – zwei Teile in einem Lauf:

1) Laborgeräte: Surplex (Kategorie Labortechnik), Troostwijk (Industriekategorie) und NetBid (Chemie/Pharma),
   gefiltert über Suchwörter aus auktions_config.json.
2) Versteigerungen in Österreich: justiz-auktion.de (Filter Österreich, neu eingestellt) mit Suchwörtern
   und die Versteigerungsedikte des BMF (neue Termine).

Jede Position wird nur einmal gemeldet (auktions_state.json).
Modi (BOT_MODUS): normal | test (zeigt nur, was gemeldet würde, schickt nichts) | erstlauf (merkt sich alles, schickt nur eine Zusammenfassung)
"""
import html as htmlmod
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta

import requests

from dealbot import HEADERS, telegram

MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()
CFG = json.load(open("auktions_config.json", encoding="utf-8"))
STATE_DATEI = "auktions_state.json"
WIEN = timezone(timedelta(hours=1))


def lade_state():
    try:
        return json.load(open(STATE_DATEI, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {"gesehen": []}


def get(url, **k):
    return requests.get(url, headers=HEADERS, timeout=30, **k)


def text(s):
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def zahl(t):
    try:
        return float(t.replace(".", "").replace(",", "."))
    except (ValueError, AttributeError):
        return 0.0


def eur(x):
    return f"{x:,.0f} €".replace(",", ".")


def einschaetzung(p):
    """Grobe Wert-Einschätzung aus der Richtwert-Tabelle in auktions_config.json + Link zu verkauften eBay-Angeboten."""
    from urllib.parse import quote_plus
    t = p["titel"].lower()
    zeilen = []
    for w in CFG["werte"]:
        if any(k in t for k in w["wenn"]):
            zeilen.append(f"💶 Richtwert {w['name']}: neu ca. {eur(w['neu'][0])}–{eur(w['neu'][1])} (Listenpreis), "
                          f"gebraucht realistisch {eur(w['gebraucht'][0])}–{eur(w['gebraucht'][1])}")
            g = p.get("gebot_eur") or 0
            if g and p["quelle"] != "BMF-Edikt":
                f = CFG["kosten_faktor"].get(p["quelle"], 1.0)
                k = g * f
                lo = w["gebraucht"][0]
                if k < lo * 0.5:
                    urteil = "🟢 aktuell deutlich unter Gebrauchtwert"
                elif k < lo:
                    urteil = "🟡 aktuell unter Gebrauchtwert"
                else:
                    urteil = "🔴 aktuell kein Schnäppchen mehr"
                extra = " inkl. ca. Aufgeld + MwSt" if f > 1 else ""
                zeilen.append(f"{urteil} (dein Preis jetzt ≈ {eur(k)}{extra}, ohne Transport; Gebote steigen bis zum Ende)")
            break
    else:
        if p["quelle"] != "BMF-Edikt":
            zeilen.append("💶 Kein Richtwert hinterlegt – Vergleich über den Link unten")
    if p["quelle"] != "BMF-Edikt":
        q = quote_plus(re.sub(r"\b(19|20)\d\d\b|\(.*?\)", "", p["titel"])[:70])
        zeilen.append(f'<a href="https://www.ebay.de/sch/i.html?_nkw={q}&LH_Sold=1&LH_Complete=1">eBay: tatsächlich verkauft</a>'
                      + (f' · <a href="https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz?keyword={q}">willhaben</a>'
                         if p["quelle"] == "Justiz-Auktion" else ""))
    return zeilen


def trifft(titel, woerter, aus):
    t = titel.lower()
    if any(a in t for a in aus):
        return None
    for w in woerter:
        if re.search(r"(?<![a-zäöü])" + re.escape(w), t):
            return w
    return None


def ende_txt(ts):
    try:
        return datetime.fromtimestamp(int(ts), WIEN).strftime("%d.%m. %H:%M")
    except (TypeError, ValueError):
        return "?"


# ---------- Laborgeräte ----------

def tbauctions(name, basis, url):
    """Surplex und Troostwijk laufen auf derselben Plattform (__NEXT_DATA__ -> lotsData.results)."""
    r = get(url)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not m:
        print(f"[{name}] keine Daten (HTTP {r.status_code})")
        return []
    lose = json.loads(m.group(1))["props"]["pageProps"].get("lotsData", {}).get("results", [])
    out = []
    for l in lose:
        geb = (l.get("currentBidAmount") or {}).get("cents")
        ort = l.get("location") or {}
        out.append({
            "id": f"{name}:{l.get('id')}",
            "quelle": name,
            "titel": l.get("title") or "",
            "preis": f"{geb/100:,.0f} €".replace(",", ".") if geb else "kein Gebot",
            "gebot_eur": geb / 100 if geb else 0,
            "gebote": l.get("bidsCount", 0),
            "ende": ende_txt(l.get("endDate")),
            "ort": f"{ort.get('city','')} ({(ort.get('countryCode') or '').upper()})",
            "link": f"{basis}/l/{l.get('urlSlug')}",
        })
    print(f"[{name}] {len(out)} Lose gelesen")
    return out


def netbid(url):
    h = get(url).text
    out, ids = [], set()
    for m in re.finditer(r'href="(/(?:en|de)/positi\w+/(\d+-\d+)-([^"]+))"', h):
        pfad, pid, slug = m.groups()
        if pid in ids:
            continue
        ids.add(pid)
        out.append({"id": f"NetBid:{pid}", "quelle": "NetBid", "titel": slug.replace("-", " "),
                    "preis": "siehe Link", "gebote": "?", "ende": "siehe Link", "ort": "",
                    "link": "https://www.netbid.com" + pfad})
    print(f"[NetBid] {len(out)} Positionen gelesen")
    return out


def labor():
    c = CFG["labor"]
    alle = []
    for name, basis, url in c["quellen"]:
        try:
            alle += netbid(url) if name == "NetBid" else tbauctions(name, basis, url)
        except Exception as e:  # eine Quelle darf ausfallen
            print(f"[{name}] Fehler: {e}")
    treffer = []
    for p in alle:
        w = trifft(p["titel"], c["suchwoerter"], c["ausschliessen"])
        if w:
            p["wort"] = w
            treffer.append(p)
    return treffer


# ---------- Versteigerungen AT ----------

def justiz():
    c = CFG["justiz"]
    s = requests.Session()
    s.headers.update(HEADERS)
    s.get("https://www.justiz-auktion.de/?cc=AT", timeout=30)
    out = []
    for start in range(0, c["seiten"] * 10, 10):
        url = "https://www.justiz-auktion.de/neu-eingestellt" if start == 0 else \
            f"https://www.justiz-auktion.de/auction_search.php?start={start}"
        h = s.get(url, timeout=30).text
        slugs = list(dict.fromkeys(re.findall(r'href="([A-Za-z0-9][^"/]*-(\d{6}))"', h)))
        for i, (slug, aid) in enumerate(slugs):
            a = h.find(slug)
            b = h.find(slugs[i + 1][0]) if i + 1 < len(slugs) else a + 3000
            block = text(h[a:b])
            titel = slug.rsplit("-", 1)[0]
            for a, b in [("period", "."), ("comma", ","), ("ouml", "ö"), ("auml", "ä"), ("uuml", "ü"), ("Ouml", "Ö"),
                         ("Auml", "Ä"), ("Uuml", "Ü"), ("szlig", "ß"), ("amp", "&")]:
                titel = titel.replace(a, b)
            titel = re.sub(r"\s+", " ", titel.replace("-", " ")).strip()
            gebot = re.search(r"Startgebot:\s*([\d.,]+)\s*€\s*([\d.,]+)\s*€", block)
            ende = re.search(r"\((\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}) Uhr\)", block)
            land = re.search(r"Bundesland:\s*([A-Za-zäöüÄÖÜ]+)", block)
            out.append({"id": f"Justiz:{aid}", "quelle": "Justiz-Auktion", "titel": titel,
                        "preis": f"{gebot.group(2)} € (Start {gebot.group(1)} €)" if gebot else "?",
                        "gebot_eur": max(zahl(gebot.group(1)), zahl(gebot.group(2))) if gebot else 0,
                        "gebote": "", "ende": ende.group(1) if ende else "?",
                        "ort": (land.group(1) if land else "") + (" · Versand" if "Versand" in block else ""),
                        "link": "https://www.justiz-auktion.de/" + slug})
    print(f"[Justiz] {len(out)} Positionen gelesen")
    treffer = []
    for p in out:
        w = trifft(p["titel"], c["suchwoerter"], c["ausschliessen"])
        if w:
            p["wort"] = w
            treffer.append(p)
    return treffer


def edikte():
    url = "https://www.bmf.gv.at/public/informationen/versteigerungsedikte.html"
    h = get(url).text
    out = []
    for m in re.finditer(r'href="(/dam/jcr:[^"]+\.pdf)"[^>]*>(.*?)</a>', h, re.S):
        t = text(m.group(2))
        if "Versteigerung" not in t:
            continue
        plz = re.search(r"in (\d{4})", t)
        if CFG["edikte"]["plz_anfang"] and not (plz and plz.group(1)[0] in CFG["edikte"]["plz_anfang"]):
            continue
        out.append({"id": "BMF:" + m.group(1).split("jcr:")[1][:36], "quelle": "BMF-Edikt", "titel": t,
                    "preis": "", "gebote": "", "ende": "", "ort": "", "wort": "Edikt",
                    "link": "https://www.bmf.gv.at" + m.group(1)})
    print(f"[BMF] {len(out)} Edikte (gefiltert)")
    return out


# ---------- Ausgabe ----------

def zeile(p):
    teile = [f"<b>{htmlmod.escape(p['titel'][:110])}</b>"]
    info = " · ".join(x for x in [p["preis"], f"{p['gebote']} Gebote" if p["gebote"] not in ("", "?") else "",
                                   f"Ende {p['ende']}" if p["ende"] else "", p["ort"]] if x)
    if info:
        teile.append(info)
    teile += einschaetzung(p)
    teile.append(f"{p['quelle']} · <a href=\"{p['link']}\">ansehen</a>")
    return "\n".join(teile)


def senden(kopf, liste):
    if not liste:
        return
    block, nachrichten = kopf, []
    for p in liste:
        z = "\n\n" + zeile(p)
        if len(block) + len(z) > 3600:
            nachrichten.append(block)
            block = kopf + " (Forts.)"
        block += z
    nachrichten.append(block)
    for n in nachrichten:
        if MODUS == "test":
            print("---- WÜRDE SENDEN ----\n" + n)
        else:
            telegram(n)


def main():
    state = lade_state()
    gesehen = set() if MODUS == "test" else set(state["gesehen"])
    lab, ver = labor(), justiz() + edikte()
    neu_lab = [p for p in lab if p["id"] not in gesehen]
    neu_ver = [p for p in ver if p["id"] not in gesehen]
    print(f"Labor: {len(lab)} Treffer, {len(neu_lab)} neu · Versteigerungen: {len(ver)} Treffer, {len(neu_ver)} neu")

    if MODUS == "erstlauf":
        telegram(f"🔨 Auktions-Bot gestartet\nLabor: {len(lab)} passende Lose aktuell\n"
                 f"Versteigerungen AT: {len(ver)} passende Positionen/Edikte\nAb jetzt kommen nur noch neue.")
    else:
        senden("🔬 Neue Laborgeräte in Auktionen", neu_lab)
        senden("🔨 Neue Versteigerungen (AT)", neu_ver)

    if MODUS != "test":
        state["gesehen"] = (state["gesehen"] + [p["id"] for p in neu_lab + neu_ver])[-3000:]
        json.dump(state, open(STATE_DATEI, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
    sys.exit(0)
