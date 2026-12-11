"""Einmaliger Markt-Check auf willhaben: Anzahl, Preise, Händler/privat, Anzeigenalter (nur Log)."""
import json
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from urllib.parse import quote_plus

import requests

from dealbot import HEADERS

SUCHEN = sys.argv[1:] or [
    "optiplex", "elitedesk", "thinkcentre", "prodesk",
    "büro pc i5", "office pc i7",
    "gaming pc gtx 1650", "gaming pc gtx 1660", "gaming pc rx 6600", "gaming pc rtx 3060",
    "einsteiger gaming pc",
]
GEBIETE = {"Österreich": None, "Tirol": 7}


def attr(a, name):
    for x in a.get("attributes", {}).get("attribute", []):
        if x.get("name") == name:
            return (x.get("values") or [""])[0]
    return ""


def preis(a):
    p = attr(a, "PRICE") or attr(a, "PRICE_FOR_DISPLAY")
    try:
        return float(re.sub(r"[^\d,.]", "", p).replace(".", "").replace(",", "."))
    except ValueError:
        return None


def alter_tage(a):
    s = attr(a, "PUBLISHED")
    try:
        t = datetime.fromtimestamp(int(s) / 1000, tz=timezone.utc)
        return (datetime.now(timezone.utc) - t).days
    except (ValueError, TypeError):
        return None


erstes = True
for s in SUCHEN:
    # "+300 suchbegriff" -> alle Anzeigen in ganz Österreich ab 300 € mit Titel auflisten
    zeigen = 0
    if s.startswith("+"):
        zahl_, s = s[1:].split(" ", 1)
        zeigen = float(zahl_)
    for gebiet, area in GEBIETE.items():
        url = ("https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz?keyword="
               + quote_plus(s) + "&rows=100" + (f"&areaId={area}" if area else ""))
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
        except requests.RequestException as e:
            print(f"### {s} [{gebiet}]: Fehler {e}")
            continue
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
        if not m:
            print(f"### {s} [{gebiet}]: HTTP {r.status_code}, keine Daten")
            continue
        sr = json.loads(m.group(1))["props"]["pageProps"].get("searchResult", {})
        liste = sr.get("advertSummaryList", {}).get("advertSummary", []) or []
        gesamt = sr.get("rowsFound")
        if erstes and liste:
            print("ATTR:", [x.get("name") for x in liste[0].get("attributes", {}).get("attribute", [])])
            erstes = False
        preise = [p for p in (preis(a) for a in liste) if p and 20 <= p <= 5000]
        privat = sum(1 for a in liste if attr(a, "ISPRIVATE") == "1")
        haendler = sum(1 for a in liste if attr(a, "ISPRIVATE") == "0")
        alter = [t for t in (alter_tage(a) for a in liste) if t is not None]
        info = f"### {s} [{gebiet}]: gesamt {gesamt}, geladen {len(liste)}, privat {privat}, Händler {haendler}"
        if preise:
            q = statistics.quantiles(preise, n=4) if len(preise) >= 4 else [min(preise)] * 3
            info += (f" | Preis Median {statistics.median(preise):.0f} €, 25–75 %: {q[0]:.0f}–{q[2]:.0f} €")
        if alter:
            info += (f" | Alter Median {statistics.median(alter):.0f} Tage, <7 T: {sum(t < 7 for t in alter)},"
                     f" >60 T: {sum(t > 60 for t in alter)}")
        print(info)
        if zeigen and not area:
            for a in sorted(liste, key=lambda a: preis(a) or 0):
                if (preis(a) or 0) >= zeigen:
                    print(f"   {preis(a)} € | {'P' if attr(a, 'ISPRIVATE') == '1' else 'H'} | {alter_tage(a)} T | "
                          f"{(a.get('description') or attr(a, 'HEADING'))[:70]} | {attr(a, 'LOCATION')}")
        if area and not zeigen:
            for a in liste[:12]:
                print(f"   {preis(a)} € | {'P' if attr(a, 'ISPRIVATE') == '1' else 'H'} | {alter_tage(a)} T | "
                      f"{(a.get('description') or attr(a, 'HEADING'))[:70]} | {attr(a, 'LOCATION')}")
        time.sleep(2)
