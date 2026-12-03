"""Einmalige willhaben-Suche nach PC-Teilen (nur Ausgabe im Log, schickt nichts)."""
import json
import re
import sys
from urllib.parse import quote_plus

import requests

from dealbot import HEADERS

SUCHEN = sys.argv[1:] or ["9800x3d", "7800x3d", "b850 tuf", "ddr5 6000 32gb", "fury beast ddr5",
                          "vengeance ddr5 6000", "flare x5", "north xl", "pure power 12 850",
                          "liquid freezer iii 360", "sn7100", "990 pro 1tb", "sn850x 1tb", "kc3000 1tb"]
OVP = ["ovp", "originalverpack", "original verpack", "versiegelt", "sealed", "ungeöffnet", "ungeoeffnet",
       "unbenutzt", "neu", "rechnung", "garantie"]


def attr(a, name):
    for x in a.get("attributes", {}).get("attribute", []):
        if x.get("name") == name:
            return (x.get("values") or [""])[0]
    return ""


for s in SUCHEN:
    url = ("https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz?keyword="
           + quote_plus(s) + "&rows=60&sort=1")
    try:
        r = requests.get(url, headers=HEADERS, timeout=30)
    except requests.RequestException as e:
        print(f"\n### {s}: Fehler {e}")
        continue
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not m:
        print(f"\n### {s}: HTTP {r.status_code}, keine Daten")
        continue
    d = json.loads(m.group(1))
    try:
        liste = d["props"]["pageProps"]["searchResult"]["advertSummaryList"]["advertSummary"]
    except (KeyError, TypeError):
        print(f"\n### {s}: Struktur unbekannt: {list(d['props']['pageProps'].keys())[:15]}")
        continue
    print(f"\n### {s}: {len(liste)} Anzeigen")
    if liste and s == SUCHEN[0]:
        print("ATTR:", [(x.get("name"), (x.get("values") or [""])[0][:40]) for x in liste[0].get("attributes", {}).get("attribute", [])])
        print("KEYS:", list(liste[0].keys()))
    for a in liste:
        titel = a.get("description") or attr(a, "HEADING")
        text = (titel + " " + attr(a, "BODY_DYN")).lower()
        treffer = [w for w in OVP if w in text]
        print(f"  {attr(a, 'PRICE_FOR_DISPLAY') or attr(a, 'PRICE')} € | {titel[:90]} | {attr(a, 'LOCATION')} "
              f"| {attr(a, 'PUBLISHED_String')} | {','.join(treffer)} | https://www.willhaben.at/iad/{attr(a, 'SEO_URL')}")
        body = attr(a, "BODY_DYN")
        if body:
            print("      »", re.sub(r"\s+", " ", body)[:260])
