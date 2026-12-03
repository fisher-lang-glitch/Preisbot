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


def _next(h):
    import json
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
    return json.loads(m.group(1)) if m else None


def _schluessel(o, pfad="", tiefe=0, aus=None):
    """Sucht Listen von Objekten mit 'title'/'name' im JSON (fuer Lose)."""
    aus = [] if aus is None else aus
    if tiefe > 9:
        return aus
    if isinstance(o, dict):
        for k, v in o.items():
            _schluessel(v, f"{pfad}.{k}", tiefe + 1, aus)
    elif isinstance(o, list) and o and isinstance(o[0], dict):
        ks = set(o[0].keys())
        if ks & {"title", "name", "displayId", "urlSlug", "slug"}:
            aus.append((pfad, len(o), sorted(ks)[:25]))
        for i, v in enumerate(o[:2]):
            _schluessel(v, f"{pfad}[{i}]", tiefe + 1, aus)
    return aus


def probe2():
    import json
    get = lambda u: requests.get(u, headers=HEADERS, timeout=25)
    # NetBid
    h = get("https://www.netbid.com/en/positions/chemistry-pharmacy").text
    pos = list(dict.fromkeys(re.findall(r'href="(/en/positions/\d+[^"]*)"', h)))
    print("NETBID Positionslinks:", len(pos)); [print("  ", x) for x in pos[:6]]
    i = h.find(pos[0]) if pos else -1
    if i > 0:
        print("  KONTEXT:", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " | ", h[i-200:i+1500]))[:900])
    nx = re.findall(r'href="([^"]*page=\d[^"]*)"', h)[:3]; print("  Seiten:", nx)
    # Troostwijk
    h = get("https://www.troostwijkauctions.com/de/search?q=labor").text
    cat = re.findall(r'href="([^"]*7597c57a4907[^"]*)"', h)[:2]; print("TROOSTWIJK Kat-Link:", cat)
    d = _next(h)
    if d:
        for x in _schluessel(d)[:15]: print("  TW", x)
    # Surplex
    h = get("https://www.surplex.com/de/auctions").text
    cat = list(dict.fromkeys(re.findall(r'href="([^"]*labor[^"]*)"', h, re.I)))[:5]; print("SURPLEX Labor-Links:", cat)
    d = _next(h)
    if d:
        for x in _schluessel(d)[:15]: print("  SX", x)
    # Justiz-Auktion
    h = get("https://www.justiz-auktion.de/").text
    hr = list(dict.fromkeys(re.findall(r'href="([^"#]+)"', h)))
    print("JUSTIZ Links:", len(hr)); [print("  ", x) for x in hr[:60]]
    for f in re.findall(r'<form[^>]*>', h)[:3]: print("  FORM", f)
    # BMF
    h = get("https://www.bmf.gv.at/public/informationen/versteigerungsedikte.html").text
    i = h.find("Versteigerungsedikte", h.find("<main") if "<main" in h else 0)
    print("BMF:", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " | ", h[i:i+3000]))[:1500])
    hr = [x for x in re.findall(r'href="([^"#]+)"', h) if "edikt" in x.lower() or x.lower().endswith(".pdf")]
    print("  BMF Links:", hr[:15])


def probe3():
    import json
    get = lambda u, **k: requests.get(u, headers=HEADERS, timeout=25, **k)
    for name, u in [("TW", "https://www.troostwijkauctions.com/de/c/weitere-industriekategorien/6319e404-42d1-4701-87a1-7597c57a4907?sorting=END_DATE_ASC&page=1"),
                    ("SX", "https://www.surplex.com/de/c/weitere-industriekategorien/labortechnik/ae9dfc3f-d6ed-4f5b-b8e3-cb9791bd2acf")]:
        r = get(u); h = r.text
        print(f"{name} HTTP {r.status_code} -> {r.url} len={len(h)}")
        d = _next(h)
        if not d:
            print("  kein __NEXT_DATA__"); continue
        for x in _schluessel(d)[:20]:
            if "footer" in x[0] or "menuCategories" in x[0]:
                continue
            print("  ", x)
        pp = d["props"]["pageProps"]
        print("  pageProps keys:", list(pp.keys())[:30])
        txt = json.dumps(pp)
        i = txt.find('"urlSlug"')
        print("  BEISPIEL:", txt[max(0,i-1200):i+600])
    # Justiz-Auktion
    s_ = requests.Session(); s_.headers.update(HEADERS)
    s_.get("https://www.justiz-auktion.de/?cc=AT", timeout=25)
    r = s_.get("https://www.justiz-auktion.de/neu-eingestellt", timeout=25); h = r.text
    print("JA neu HTTP", r.status_code, len(h))
    items = re.findall(r'href="([A-Za-z0-9][^"/]*-\d{6})"', h)
    print("  Items:", len(items), items[:5])
    if items:
        i = h.find(items[0])
        print("  KONTEXT:", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " | ", h[i-300:i+1800]))[:1200])
    pg = re.findall(r'href="([^"]*(?:seite|page|start)=[^"]*)"', h)[:5]; print("  Seiten:", pg)
    r = s_.post("https://www.justiz-auktion.de/suche", data={"q": "Labor", "quick_q": "Labor"}, timeout=25)
    print("  Suche Labor HTTP", r.status_code, r.url, "Items:", len(re.findall(r'href="([A-Za-z0-9][^"/]*-\d{6})"', r.text)))
    for f in re.findall(r'<input[^>]+>', h)[:12]: print("   INPUT", f[:160])


if __name__ == "__main__":
    if MODUS == "probe":
        probe()
        sys.exit(0)
    if MODUS == "probe3":
        probe3()
        sys.exit(0)
    if MODUS == "probe2":
        probe2()
        sys.exit(0)
    print("Noch nicht fertig: nur Modus 'probe' verfügbar.")
