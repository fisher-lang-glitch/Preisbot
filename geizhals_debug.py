"""Einmalige Analyse von Geizhals-Seiten (nur Log)."""
import html, json, re, sys, time
import requests
from dealbot import HEADERS
from preisbot import _jsonld_bloecke, _alle_objekte, preis_aus_html

for url in sys.argv[1:]:
    r = requests.get(url, headers=HEADERS, timeout=30)
    h = r.text
    t = re.search(r"<title>(.*?)</title>", h, re.S)
    print(f"\n### {url}\nHTTP {r.status_code} | {html.unescape(t.group(1).strip()) if t else '?'} | Laenge {len(h)}")
    print("Bot-Preis:", preis_aus_html(h))
    for b in _jsonld_bloecke(h):
        for o in _alle_objekte(b):
            typ = str(o.get("@type"))
            if typ in ("Product", "AggregateOffer", "Offer", "ProductGroup"):
                print(" JSONLD", typ, "|", str(o.get("name"))[:80], "| low", o.get("lowPrice"), "| price", o.get("price"), "| n", o.get("offerCount"))
    namen = set()
    for m in re.finditer(r'href="(/?[^"]*-a(\d+)\.html)[^"]*"[^>]*>([^<]{6,120})<', h):
        if m.group(2) in namen:
            continue
        namen.add(m.group(2))
        rest = h[m.end():m.end() + 3000]
        p = re.search(r'€\s*([\d.]+,\d\d)', rest)
        print(f"  {p.group(1) if p else '?':>9} | {html.unescape(m.group(3).strip())[:90]} | a{m.group(2)}")
    print(" 'Prime' auf Seite:", "prime" in h.lower(), "| 'a3430251':", "3430251" in h)
    time.sleep(6)
