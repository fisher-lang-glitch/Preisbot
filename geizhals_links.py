"""Einmalig: volle Produktlinks einer Geizhals-Kategorieseite ausgeben (nur Log)."""
import html, re, sys
import requests
from dealbot import HEADERS

for url in sys.argv[1:]:
    h = requests.get(url, headers=HEADERS, timeout=30).text
    gesehen = set()
    for m in re.finditer(r'href="([^"]*-a(\d+)\.html)[^"]*"[^>]*>([^<]{6,140})<', h):
        if m.group(2) in gesehen:
            continue
        gesehen.add(m.group(2))
        link = m.group(1)
        if link.startswith("/"):
            link = "https://geizhals.at" + link
        print(f"{html.unescape(m.group(3).strip())[:90]} | {link}")
