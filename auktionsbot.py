"""Auktions-Bot: Labor-/Pharmageräte aus Industrieauktionen und behördliche Versteigerungen.

Modi (BOT_MODUS): normal | probe | test
probe = prüft nur, welche Quellen erreichbar sind und wie die Seiten aufgebaut sind (schickt nichts).
"""
import os
import re
import sys

import requests

from dealbot import HEADERS

MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()

PROBE_URLS = [
    "https://www.netbid.com/en/positions/chemistry-pharmacy",
    "https://www.netbid.com/de/positionen/chemie-pharmazie",
    "https://www.troostwijkauctions.com/de/search?q=labor",
    "https://www.troostwijkauctions.com/en/search?term=laboratory",
    "https://www.surplex.com/de/suche.html?q=labor",
    "https://www.surplex.com/en/search.html?q=laboratory",
    "https://www.truck1.at/gebrauchte/industriemaschinen/laborgerate",
    "https://justiz-auktion.at/",
    "https://justiz-auktion.de/",
    "https://www.bmf.gv.at/public/informationen/versteigerungsedikte.html",
    "https://www.dorotheum.com/de/",
]


def probe():
    for url in PROBE_URLS:
        try:
            r = requests.get(url, headers=HEADERS, timeout=25, allow_redirects=True)
        except requests.RequestException as e:
            print(f"\n### {url}\n  FEHLER {e.__class__.__name__}")
            continue
        h = r.text or ""
        titel = re.search(r"<title[^>]*>(.*?)</title>", h, re.S | re.I)
        print(f"\n### {url}\n  HTTP {r.status_code} -> {r.url}  len={len(h)}  "
              f"title={titel.group(1).strip()[:90] if titel else '-'}")
        print(f"  __NEXT_DATA__={'__NEXT_DATA__' in h}  ld+json={h.count('application/ld+json')}  "
              f"captcha={'captcha' in h.lower()}  €-Zeichen={h.count('€')}")
        for m in re.findall(r'<link[^>]+(?:rss|atom)[^>]*>', h, re.I)[:3]:
            print("  FEED:", m[:200])
        hrefs = re.findall(r'href="([^"#]+)"', h)
        inter = [x for x in hrefs if re.search(r"/(l|lot|position|positions|artikel|auktion|auction|a|item|"
                                               r"angebot|lose|edikt)[/-]", x, re.I)]
        print(f"  Links gesamt={len(hrefs)}  interessant={len(inter)}")
        for x in list(dict.fromkeys(inter))[:8]:
            print("   ", x[:160])
        for m in re.findall(r'"(?:/api/[^"]{3,80}|https?://[^"]*api[^"]{3,80})"', h)[:5]:
            print("  API?", m)
        # Textprobe rund um 'Labor'
        i = h.lower().find("labor")
        if i > 0:
            print("  PROBE:", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h[i-300:i+400]))[:400])


if __name__ == "__main__":
    if MODUS == "probe":
        probe()
        sys.exit(0)
    print("Noch nicht fertig: nur Modus 'probe' verfügbar.")
