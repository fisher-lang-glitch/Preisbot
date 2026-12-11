#!/usr/bin/env python3
"""
PS5-Bot (eigenständig)
----------------------
Prüft alle PS5-Varianten (Disc, Digital, Pro, 2-Controller-Pakete, Spiel-Bundles)
auf Geizhals AT+DE und schickt eine Telegram-Nachricht, sobald eine Variante
unter dem Limit liegt (Standard: Limit = UVP).

Läuft über GitHub Actions (.github/workflows/ps5bot.yml), öfter als der Kartenbot.
Einstellungen: ps5_config.json  ·  Stand: ps5_state.json
Kauft nichts automatisch – meldet nur.
"""

import json
import os
import re
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import requests

from preisbot import (telegram, seite_pruefen, laden, speichern, euro,
                      uvp_text, jetzt_wien, chat_id_finden, TOKEN, CHAT_ID, HEADERS)

BASIS = os.path.dirname(os.path.abspath(__file__))
CONFIG_DATEI = os.path.join(BASIS, "ps5_config.json")
STATUS_DATEI = os.path.join(BASIS, "ps5_state.json")
MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()  # normal | test | status

GRUPPEN = ("PS5 mit Laufwerk", "PS5 Digital", "PS5 Pro", "Bundles")


# ---------------------------------------------------------------- Wiederverkauf (willhaben)
# Pro Modell: Suchbegriffe, Pflichtwörter (eins aus jeder Gruppe), Ausschlusswörter, plausibler Preisbereich
WV_MODELLE = {
    "PS5 Digital": {
        "suchen": ["ps5 slim digital", "playstation 5 slim digital"],
        "pflicht": [["digital"], ["slim", "cfi-20", "cfi-21", "cfi 20", "cfi 21"]],
        "verboten": ["pro", "laufwerk", "disc", "disk"],
        "bereich": (400, 1200),
    },
    "PS5 mit Laufwerk": {
        "suchen": ["ps5 slim laufwerk", "ps5 slim disc", "playstation 5 slim disc edition"],
        "pflicht": [["laufwerk", "disc", "disk", "blu-ray", "bluray"], ["slim", "cfi-20", "cfi-21", "cfi 20", "cfi 21"]],
        "verboten": ["pro", "digital", "nur laufwerk", "laufwerk für", "laufwerk fuer", "externes laufwerk"],
        "bereich": (450, 1300),
    },
    "PS5 Pro": {
        "suchen": ["ps5 pro", "playstation 5 pro", "ps5 pro 2tb", "ps5 pro konsole"],
        "pflicht": [["pro"], ["ps5", "ps 5", "playstation 5", "playstation5"]],
        "verboten": ["ps4", "für ps5 pro", "fuer ps5 pro", "for ps5 pro", "für die ps5 pro", "controller pro",
                     "edge", "1tb", "1 tb"],
        "bereich": (900, 2300),
    },
}
# gilt für alle Modelle: Defekte, Gesuche, Tausch, Zubehör, Pakete mit großen Extras
WV_VERBOTEN = ["defekt", "kaputt", "bastler", "ersatzteil", "reserviert", "suche", "gesucht", "tausch",
               "miete", "vermiete", "leihe", "account", "psn", "spiele", "games", "headset", "pulse",
               "lenkrad", "fanatec", "thrustmaster", "setup", "monitor", "tv", "fernseher", "pc",
               "gaming pc", "sim rig", "simracing", "cockpit", "skin", "hülle", "cover", "ladestation", "standfuß",
               "standfuss", "seitenplatte", "blende", "kühler", "lüfter", "zusätzlich", "extra ssd", "2 controller",
               "2x controller", "zwei controller", "3 controller", "elgato", "gta", "fifa", "fc 2",
               "bundle", "paket", "set", "konvolut", "elite", "vr", "portal",
               "spiel", "gta6", "gta 6", "cod", "codww2", "call of duty", "crimson", "4tb", "extra",
               "2 dualsense", "2× dualsense", "2x dualsense", "2 dualsense-controller", "scuf",
               "anniversary", "limited", "viel zubehör", "jailbreak", "firmware", "fw", "deluxe", "nachbau"]
WV_NEU = ["neu & ovp", "neu und ovp", "neu+ovp", "neu/ovp", "neu, ovp", "neu ovp", "versiegelt",
          "ungeöffnet", "ungeoeffnet", "originalverpackt", "orginalverpackt", "sealed", "nagelneu", "brandneu"]
# klingt nach neu, ist aber gebraucht
WV_NICHT_NEU = ["wie neu", "neuwertig", "kaum benutzt", "kaum gespielt", "gebraucht", "1x an", "monat alt",
                "monate alt", "wochen alt", "top zustand", "benutzt"]
ABSCHLAG = 0.93          # Angebotspreis -> realistisch erzielter Preis
VERSAND = 12.0           # versichertes Paket ca.
WV_STUNDEN = 6           # so oft willhaben neu abfragen


def _attr(a, name):
    for x in a.get("attributes", {}).get("attribute", []):
        if x.get("name") == name:
            return (x.get("values") or [""])[0]
    return ""


def _wh_preis(a):
    p = _attr(a, "PRICE") or _attr(a, "PRICE_FOR_DISPLAY")
    try:
        return float(re.sub(r"[^\d,.]", "", p).replace(".", "").replace(",", "."))
    except ValueError:
        return None


def _wh_suche(begriff):
    url = ("https://www.willhaben.at/iad/kaufen-und-verkaufen/marktplatz?keyword="
           + quote_plus(begriff) + "&rows=100")
    r = requests.get(url, headers=HEADERS, timeout=30)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not m:
        raise RuntimeError(f"willhaben HTTP {r.status_code}, keine Daten")
    sr = json.loads(m.group(1))["props"]["pageProps"].get("searchResult", {})
    return sr.get("advertSummaryList", {}).get("advertSummary", []) or []


def _hat(t, w):
    """Wort/Phrase als ganzes Wort im Titel? ('pro' trifft nicht 'produkt', 'set' nicht 'zurückgesetzt')"""
    return re.search(r"(?<![a-z0-9äöüß])" + re.escape(w.strip()) + r"(?![a-z0-9äöüß])", t) is not None


def _ohne_ausreisser(werte):
    if len(werte) < 6:
        return werte
    q1, _, q3 = statistics.quantiles(werte, n=4)
    iqr = q3 - q1
    return [w for w in werte if q1 - 1.5 * iqr <= w <= q3 + 1.5 * iqr]


def wiederverkauf_ermitteln(protokoll=True):
    """Gibt {gruppe: {...}} mit Schätzwerten zurück. Wirft keine Fehler nach außen."""
    ergebnis = {}
    for gruppe, mdl in WV_MODELLE.items():
        gesehen, neu, gebraucht = set(), [], []
        try:
            for s in mdl["suchen"]:
                for a in _wh_suche(s):
                    aid = a.get("id")
                    if aid in gesehen:
                        continue
                    gesehen.add(aid)
                    titel = (a.get("description") or _attr(a, "HEADING") or "").lower()
                    t = f" {titel} "
                    p = _wh_preis(a)
                    grund = None
                    if _attr(a, "ISPRIVATE") != "1":
                        grund = "Händler"
                    elif p is None or not (mdl["bereich"][0] <= p <= mdl["bereich"][1]):
                        grund = "Preis außerhalb"
                    elif not all(any(_hat(t, w) for w in gr) for gr in mdl["pflicht"]):
                        grund = "falsches Modell"
                    elif any(_hat(t, w) for w in mdl["verboten"] + WV_VERBOTEN):
                        grund = "Ausschlusswort"
                    if grund:
                        continue
                    ist_neu = (any(w in t for w in WV_NEU) or (_hat(t, "ovp") and _hat(t, "neu"))) \
                        and not any(w in t for w in WV_NICHT_NEU)
                    (neu if ist_neu else gebraucht).append((p, titel))
                time.sleep(3)
        except Exception as ex:  # noqa: BLE001
            print(f"[WV] {gruppe}: Fehler {ex}")
            continue
        n_werte = _ohne_ausreisser(sorted(p for p, _ in neu))
        g_werte = _ohne_ausreisser(sorted(p for p, _ in gebraucht))
        if protokoll:
            print(f"\n[WV] {gruppe}: {len(neu)} neu/OVP, {len(gebraucht)} gebraucht (nach Filter)")
            for p, t in sorted(neu):
                print(f"   NEU  {p:>7.0f} € | {t[:80]}" + ("" if p in n_werte else "  [Ausreißer]"))
            for p, t in sorted(gebraucht):
                print(f"   GEBR {p:>7.0f} € | {t[:80]}" + ("" if p in g_werte else "  [Ausreißer]"))
        eintrag = {"zeit": datetime.now(timezone.utc).isoformat(timespec="minutes"),
                   "anzahl_neu": len(n_werte), "anzahl_gebraucht": len(g_werte)}
        if len(n_werte) >= 4:
            eintrag["neu_median"] = statistics.median(n_werte)
            eintrag["neu_q1"] = statistics.quantiles(n_werte, n=4)[0]
        if len(g_werte) >= 4:
            eintrag["gebr_median"] = statistics.median(g_werte)
            eintrag["gebr_q1"] = statistics.quantiles(g_werte, n=4)[0]
        # Basis für die Rechnung: neue (versiegelte) Ware, sonst gebraucht
        basis = eintrag.get("neu_median") or eintrag.get("gebr_median")
        if basis:
            eintrag["verkauf_realistisch"] = round(basis * ABSCHLAG)
            eintrag["basis"] = "neu/OVP" if eintrag.get("neu_median") else "gebraucht"
            ergebnis[gruppe] = eintrag
            print(f"[WV] {gruppe}: Basis {eintrag['basis']} Median {basis:.0f} € -> realistisch "
                  f"{eintrag['verkauf_realistisch']} €")
        else:
            print(f"[WV] {gruppe}: zu wenige passende Anzeigen")
    return ergebnis


def wv_fuer(e, wv):
    """Wiederverkaufswert für einen Artikel (Bundles/Pakete -> Basiskonsole, Extras nicht eingerechnet)."""
    n = e["name"]
    if "Pro" in n:
        g = "PS5 Pro"
    elif "Digital" in n:
        g = "PS5 Digital"
    else:
        g = "PS5 mit Laufwerk"
    return wv.get(g), g


def marge_text(preis, e, wv):
    d, g = wv_fuer(e, wv)
    if not d:
        return ""
    vk = d["verkauf_realistisch"]
    marge = vk - preis - VERSAND
    extra = " (Extras wie Spiel/2. Controller nicht eingerechnet)" if e.get("gruppe") == "Bundles" or "Controller" in e["name"] else ""
    zeichen = "✅" if marge >= 50 else ("⚖️" if marge >= 0 else "❌")
    return (f"\n{zeichen} Wiederverkauf willhaben ({d['basis']}, {d.get('anzahl_neu' if d['basis'] == 'neu/OVP' else 'anzahl_gebraucht')} Anzeigen): "
            f"realistisch ~{euro(vk)} → Marge nach Versand ca. <b>{marge:+.0f} €</b>{extra}")


UVP_GRUPPE = {"PS5 mit Laufwerk": 649.99, "PS5 Digital": 599.99, "PS5 Pro": 899.99}
SYMBOL = {"PS5 mit Laufwerk": "💿", "PS5 Digital": "💾", "PS5 Pro": "⭐", "Bundles": "🎁"}
KURZ = {"PS5 mit Laufwerk": "Disc", "PS5 Digital": "Digital", "PS5 Pro": "Pro", "Bundles": "Bundles"}


def ke(p):
    """Kurz-Euro ohne Cent: 1.299 €"""
    return f"{p:,.0f} €".replace(",", ".")


def kurzname(n):
    return (n.replace("Bundle: ", "").replace("PS5 Slim ", "").replace("PS5 ", "")
             .replace(" + 2 Controller", " +2 Contr.").replace("Limited Edition", "LE"))


def marge_zahl(preis, e, wv):
    d, _ = wv_fuer(e, wv)
    if not d:
        return None, None
    return d["verkauf_realistisch"], d["verkauf_realistisch"] - preis - VERSAND


def ampel(m):
    return "✅" if m >= 50 else ("⚖️" if m >= 0 else "❌")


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
        telegram("✅ <b>PS5-Bot läuft!</b>\nDu bekommst eine Nachricht, sobald eine PS5 "
                 "(Disc, Digital, Pro oder Bundle) bei oder unter deinem Limit auftaucht.")

    # Wiederverkaufswerte alle paar Stunden frisch von willhaben
    wv = status.get("wiederverkauf", {})
    alt_zeit = min((d.get("zeit", "") for d in wv.values()), default="")
    if MODUS in ("status", "wv") or not wv or alt_zeit < (datetime.now(timezone.utc) - timedelta(hours=WV_STUNDEN)).isoformat(timespec="minutes"):
        neu_wv = wiederverkauf_ermitteln()
        if neu_wv:
            wv = {**wv, **neu_wv}
            status["wiederverkauf"] = wv
    if MODUS == "wv":
        speichern(STATUS_DATEI, status)
        return

    treffer, zeilen, fehler = [], {g: [] for g in GRUPPEN}, []
    gebremst = 0
    for e in artikel:
        name, gruppe = e["name"], e.get("gruppe", "Bundles")
        alt = status["artikel"].get(e["url"], {})
        if gebremst >= 2:
            if alt.get("preis") is not None:
                zeilen[gruppe].append(f"• {name}: {euro(alt['preis'])}{uvp_text(alt['preis'], e.get('uvp'))} (vom letzten Lauf)")
            continue
        ergebnis = seite_pruefen(e)
        time.sleep(6)  # Geizhals schonen

        if ergebnis.get("gebremst"):
            gebremst += 1
            if gebremst == 1:
                fehler.append("• Geizhals hat gebremst – Rest kommt beim nächsten Lauf.")
            if alt.get("preis") is not None:
                zeilen[gruppe].append(f"• {name}: {euro(alt['preis'])}{uvp_text(alt['preis'], e.get('uvp'))} (vom letzten Lauf)")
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
        zeilen[gruppe].append(f"• {name}: <b>{euro(preis)}</b>{uvp_text(preis, e.get('uvp'))} (Limit {euro(limit)})")
        print(f"[ok] {name}: {preis} EUR, {lager_txt}")

        unter_limit = preis <= limit and lager is not False
        zuletzt = alt.get("gemeldet_preis")
        neu = zuletzt is None or preis <= zuletzt - abstand
        if unter_limit and neu:
            vk, m = marge_zahl(preis, e, wv)
            uvp_z = (f"UVP {euro(e['uvp'])} ({(preis - e['uvp']) / e['uvp'] * 100:+.0f} %)"
                     if e.get("uvp") else "keine eigene UVP (Paket)")
            msg = (f"🔥 <b>{name}</b>\n"
                   f"💰 <b>{euro(preis)}</b> · {uvp_z}\n"
                   f"🎯 Limit {ke(limit)} · {lager_txt}\n")
            if vk:
                msg += f"💶 Weiterverkauf ~{ke(vk)} → <b>{m:+.0f} €</b> {ampel(m)}\n"
            msg += f"<a href=\"{e['url']}\">👉 Zum Angebot</a>\nℹ️ Händler &amp; Lieferung nach AT prüfen"
            treffer.append(msg)
            gemeldet = preis
        elif not unter_limit:
            gemeldet = None
        else:
            gemeldet = zuletzt

        status["artikel"][e["url"]] = {
            "name": name, "preis": preis, "lagernd": lager, "gemeldet_preis": gemeldet,
            "zuletzt": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        }

    for t in treffer:
        telegram(t)

    _, stunde = jetzt_wien()
    heute = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if MODUS == "status" or (stunde >= std_stunde and status.get("letzte_zusammenfassung") != heute):
        uhr = datetime.fromtimestamp(jetzt_wien()[0], timezone.utc).strftime("%d.%m. %H:%M")
        text = f"🎮 <b>PS5 · Stand {uhr}</b>\n"
        for g in GRUPPEN:
            beste = None
            for e in artikel:
                if e.get("gruppe") != g:
                    continue
                p = status["artikel"].get(e["url"], {}).get("preis")
                if p is not None and (beste is None or p < beste[0]):
                    beste = (p, e)
            if g == "Bundles":
                if beste:
                    p, e = beste
                    text += (f"\n{SYMBOL[g]} <b>Bundles</b> ab <b>{ke(p)}</b> – {kurzname(e['name'])} "
                             f"<a href=\"{e['url']}\">👉</a>\n")
                continue
            uvp = UVP_GRUPPE[g]
            text += f"\n{SYMBOL[g]} <b>{KURZ[g]}</b> · UVP {euro(uvp)}\n"
            if beste:
                p, e = beste
                text += (f"🛒 Neu ab <b>{ke(p)}</b> ({(p - uvp) / uvp * 100:+.0f} %) "
                         f"<a href=\"{e['url']}\">👉</a>\n")
            d = wv.get(g)
            if d:
                m = d["verkauf_realistisch"] - uvp - VERSAND
                text += f"💶 willhaben ~{ke(d['verkauf_realistisch'])} · bei UVP-Kauf <b>{m:+.0f} €</b> {ampel(m)}\n"

        # Details aufklappbar
        det = []
        for g in GRUPPEN:
            for e in artikel:
                if e.get("gruppe") != g:
                    continue
                st = status["artikel"].get(e["url"], {})
                p = st.get("preis")
                det.append(f"{SYMBOL[g]} {kurzname(e['name'])}: " + (ke(p) if p is not None else "–"))
        if wv:
            det.append("")
            det.append("willhaben (privat, Median):")
            for g in ("PS5 mit Laufwerk", "PS5 Digital", "PS5 Pro"):
                d = wv.get(g)
                if not d:
                    continue
                t = []
                if d.get("neu_median"):
                    t.append(f"neu {ke(d['neu_median'])} ({d['anzahl_neu']})")
                if d.get("gebr_median"):
                    t.append(f"gebr. {ke(d['gebr_median'])} ({d['anzahl_gebraucht']})")
                det.append(f"{SYMBOL[g]} {KURZ[g]}: " + " · ".join(t))
            det.append("realistisch = Median −7 %, Marge nach 12 € Versand")
        text += "\n<blockquote expandable>📋 Alle Varianten\n" + "\n".join(det) + "</blockquote>"
        if fehler:
            text += "\n⚠️ " + " ".join(f.lstrip("• ") for f in fehler)
        telegram(text)
        if MODUS != "status":
            status["letzte_zusammenfassung"] = heute

    speichern(STATUS_DATEI, status)
    n = sum(len(v) for v in zeilen.values())
    print(f"Fertig: {n} Preise, {len(treffer)} Treffer, {len(fehler)} Fehler.")


if __name__ == "__main__":
    sys.exit(main())
