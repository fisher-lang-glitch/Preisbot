"""Einmalige Geizhals-Suchliste (nur Log). Argumente: Suchbegriffe."""
import html, re, sys, time
from urllib.parse import quote_plus
import requests
from dealbot import HEADERS

for s in sys.argv[1:]:
    for seite in (1, 2, 3):
        url = f"https://geizhals.at/?fs={quote_plus(s)}&hloc=at&hloc=de&sort=p&pg={seite}"
        r = requests.get(url, headers=HEADERS, timeout=30)
        print(f"\n### {s} S.{seite} HTTP {r.status_code}")
        h = r.text
        bloecke = re.split(r'(?=<article[^>]*class="[^"]*galleryview__item|<div[^>]*class="[^"]*productlist__product)', h)
        n = 0
        for b in bloecke[1:]:
            m = re.search(r'href="([^"]*-a\d+\.html)[^"]*"[^>]*>(?:\s*<[^>]+>)*\s*([^<]{8,})<', b)
            p = re.search(r'€\s*([\d.]+,\d\d)', b)
            if m:
                n += 1
                print(f"  {p.group(1) if p else '?':>9} | {html.unescape(m.group(2).strip())[:120]} | {m.group(1)[:110]}")
        if n == 0:
            print("  (keine Treffer erkannt)", len(h))
            break
        time.sleep(6)
