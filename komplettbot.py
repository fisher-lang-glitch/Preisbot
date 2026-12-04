#!/usr/bin/env python3
"""
Komplettsystem-Bot
------------------
Beobachtet alle Teile für ein neues Gaming-System auf Geizhals und rechnet
den Gesamtpreis aus, einmal mit RX 9070 und einmal mit RX 9070 XT.

Meldet per Telegram:
- jeden Morgen eine Übersicht (alle Teile, UVP, Gesamtpreis, Veränderung)
- sofort, wenn ein Teil deutlich unter seinen üblichen Preis fällt
- sofort, wenn ein Gesamtpreis unter dein Ziel fällt (falls eingestellt)
- sofort, wenn auf mydealz / Preisjäger ein Deal zu einem deiner Teile auftaucht
  (findet auch Shops, die auf Geizhals fehlen oder zu spät aktualisiert werden)

Ältere Version ohne Deal-Feeds: Branch 'komplettbot-alt' im Repo.

Einstellungen: komplett_config.json. Läuft über .github/workflows/komplettbot.yml.
Die Seiten werden mit denselben Funktionen gelesen wie beim Wiederverkauf-Bot.
"""

import json
import re
import os
import statistics
import sys
from datetime import datetime, timedelta, timezone

from dealbot import euro, jetzt_wien, laden, passt, rss_lesen, seite_lesen, speichern, telegram, uvp_text

BASIS = os.path.dirname(os.path.abspath(__file__))
CONFIG_DATEI = os.path.join(BASIS, "komplett_config.json")
STATUS_DATEI = os.path.join(BASIS, "komplett_state.json")
MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()  # normal | test | status | idealo_test
OHNE_NETZ = os.environ.get("DEALBOT_OFFLINE", "")
TITEL = "🖥️ <b>Komplettsystem-Bot</b>"


def verlauf_schreiben(teilname, url, preis):
    """Jeder gemessene Preis landet mit Zeitstempel in preisverlauf.csv (für die Preishistorie)."""
    import csv
    datei = os.path.join(os.path.dirname(os.path.abspath(__file__)), "preisverlauf.csv")
    neu = not os.path.exists(datei)
    produkt = re.sub(r"\.html.*$", "", url.rsplit("/", 1)[-1])
    with open(datei, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if neu:
            w.writerow(["zeit", "teil", "produkt", "preis"])
        w.writerow([jetzt_wien().strftime("%Y-%m-%d %H:%M"), teilname, produkt, f"{preis:.2f}"])


def teil_lesen(teil, pause, sperre):
    """Günstigster Preis über alle Seiten eines Teils -> (preis, link, fehler)."""
    import time
    bester, link, fehler = None, None, None
    for url in teil["urls"]:
        if sperre[0] >= 2:
            return None, None, "pausiert (Geizhals bremst)"
        if OHNE_NETZ:
            p, err, war_429 = teil.get("_testpreis"), None, False
        else:
            p, err, war_429 = seite_lesen(url, teil.get("muss_enthalten"))
            time.sleep(pause)
        sperre[0] = sperre[0] + 1 if war_429 else 0
        print(f"    {'ok ' if not err else 'ERR'} {p if not err else err} | {url}")
        if not err and not OHNE_NETZ:
            verlauf_schreiben(teil["name"], url, p)
        if err:
            fehler = fehler or err
        elif bester is None or p < bester:
            bester, link = p, url
    return bester, link, (None if bester is not None else (fehler or "kein Preis"))


def median_vorher(verlauf, heute, tage=7):
    grenze = (jetzt_wien() - timedelta(days=tage)).strftime("%Y-%m-%d")
    werte = [p for d, p in verlauf.items() if grenze <= d < heute]
    return statistics.median(werte) if len(werte) >= 3 else None


def deals_pruefen(cfg, status):
    """Durchsucht mydealz/Preisjäger-Feeds nach Deals zu den Teilen -> Liste von Meldungen."""
    dcfg = cfg.get("deal_feeds") or {}
    if not dcfg.get("aktiv", True) or OHNE_NETZ:
        return []
    gemeldet = status.setdefault("deal_gemeldet", [])
    meldungen, gesehen = [], set()
    for url in dcfg.get("urls", []):
        deals, err = rss_lesen(url)
        if err:
            print(f"[!] Feed {url}: {err}")
            continue
        print(f"[feed] {url}: {len(deals)} Deals")
        for d in deals:
            if d["guid"] in gemeldet or d["guid"] in gesehen:
                continue
            for t in cfg.get("teile", []):
                if t.get("fester_preis") is not None or not t.get("deal_suchwoerter"):
                    continue
                if not passt(d["titel"], {"suchwoerter": t["deal_suchwoerter"],
                                          "ausschliessen": t.get("deal_ausschliessen", [])}):
                    continue
                gesehen.add(d["guid"])
                bot = status["teile"].get(t["name"], {}).get("preis")
                zeile_preis = f"<b>{euro(d['preis'])}</b>" if d.get("preis") else "Preis siehe Deal"
                vergleich = f"\nZum Vergleich, Geizhals zuletzt: {euro(bot)}" if bot else ""
                if d.get("preis") and bot:
                    diff = bot - d["preis"]
                    vergleich += f" ({'−' if diff >= 0 else '+'}{euro(abs(diff))})"
                uvp = uvp_text(d["preis"], t.get("uvp")) if d.get("preis") else ""
                haendler = f" bei {d['haendler']}" if d.get("haendler") else ""
                meldungen.append(
                    f"{TITEL}\n🔥 <b>Deal zu deinem System</b> ({t['teil']})\n{d['titel']}\n"
                    f"{zeile_preis}{uvp}{haendler}{vergleich}\n{d['link']}")
                print(f"[deal] {t['name']}: {d['titel']}")
                break
    status["deal_gemeldet"] = (gemeldet + sorted(gesehen))[-400:]
    return meldungen


def idealo_test(cfg):
    """Prüft nur, ob idealo von GitHub aus lesbar ist (Testmodus, schickt nichts)."""
    import requests
    from dealbot import HEADERS
    for q in cfg.get("idealo_test_suchen", ["7800X3D"]):
        url = f"https://www.idealo.at/preisvergleich/MainSearchProductCategory.html?q={q}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=25)
            text = r.text.lower()
            gesperrt = any(w in text for w in ("captcha", "access denied", "zugriff verweigert", "are you a robot"))
            print(f"[idealo] {q}: HTTP {r.status_code}, {len(r.text)} Zeichen, "
                  f"{'GESPERRT' if gesperrt else 'lesbar'}, Preise im Text: {text.count('€')}")
        except Exception as e:  # noqa: BLE001
            print(f"[idealo] {q}: Fehler {e.__class__.__name__}")


def main():
    cfg = laden(CONFIG_DATEI, {})
    status = laden(STATUS_DATEI, {})
    status.setdefault("teile", {})
    status.setdefault("gemeldet", {})
    status.setdefault("letzte_uebersicht", "")
    heute = jetzt_wien().strftime("%Y-%m-%d")
    teile = cfg.get("teile", [])
    pause = float(cfg.get("pause_sekunden", 8))
    sperre = [0]
    meldungen, fehler = [], []

    if MODUS == "idealo_test":
        idealo_test(cfg)
        return 0

    if MODUS == "test":
        telegram(f"{TITEL}\n✅ Läuft! Ich beobachte {len(teile)} Teile für dein neues System "
                 f"und schicke dir jeden Morgen um {cfg.get('uebersicht_um', 8)} Uhr den Gesamtpreis.")

    for t in teile:
        st = status["teile"].setdefault(t["name"], {"verlauf": {}})
        if t.get("fester_preis") is not None:
            # Bereits gekauft: fester Preis, keine Abfrage bei Geizhals
            st.update({"preis": float(t["fester_preis"]), "link": "", "gestern": None,
                       "zeit": jetzt_wien().strftime("%d.%m. %H:%M")})
            print(f"[fix] {t['name']}: {t['fester_preis']} € (gekauft)")
            bis = t.get("rueckgabe_bis")
            if bis and bis >= heute and t.get("urls"):
                jetzt_p, link, err = teil_lesen(t, pause, sperre)
                if not err and jetzt_p is not None:
                    st["aktuell"] = jetzt_p
                    st["aktuell_zeit"] = jetzt_wien().strftime("%d.%m. %H:%M")
                    bezahlt = float(t["fester_preis"])
                    schwelle = float(cfg.get("rueckgabe_schwelle_eur", 20))
                    print(f"    Rückgabe-Check: jetzt {jetzt_p} € / bezahlt {bezahlt} € (bis {bis})")
                    key = "rueckgabe:" + t["name"]
                    if jetzt_p <= bezahlt - schwelle:
                        if status["gemeldet"].get(key) is None or jetzt_p <= status["gemeldet"][key] - 10:
                            status["gemeldet"][key] = jetzt_p
                            d = bis.split("-")
                            meldungen.append(
                                f"{TITEL}\n💸 <b>{t['name']}</b> ist jetzt <b>{euro(jetzt_p)}</b> – "
                                f"du hast {euro(bezahlt)} bezahlt (<b>{euro(bezahlt - jetzt_p)} weniger</b>)."
                                f"{uvp_text(jetzt_p, t.get('uvp'))}\nRückgabe bei {t.get('shop', 'Shop')} "
                                f"ca. bis {d[2]}.{d[1]}. – neu bestellen, altes unbenutzt zurückschicken."
                                f"\n<a href=\"{link}\">Angebot ansehen</a>")
            continue
        preis, link, err = teil_lesen(t, pause, sperre)
        if err:
            if "pausiert" not in err:
                fehler.append(f"• {t['name']}: {err}")
            print(f"[!] {t['name']}: {err}")
            continue
        verlauf = st["verlauf"]
        vorher = [d for d in sorted(verlauf) if d < heute]
        st["gestern"] = verlauf[vorher[-1]] if vorher else None
        median = median_vorher(verlauf, heute, int(cfg.get("vergleich_tage", 7)))
        verlauf[heute] = min(preis, verlauf.get(heute, preis))
        for d in sorted(verlauf)[:-60]:
            del verlauf[d]
        st.update({"preis": preis, "link": link,
                   "tiefst": min(st.get("tiefst") or preis, preis),
                   "zeit": jetzt_wien().strftime("%d.%m. %H:%M")})
        print(f"[ok] {t['name']}: {preis} €")

        # Teil deutlich unter seinem üblichen Preis?
        schwelle = float(cfg.get("teil_melden_ab_prozent_unter_ueblich", 5))
        if median and preis <= median * (1 - schwelle / 100):
            alt = status["gemeldet"].get(t["name"])
            if alt is None or preis <= alt - 5:
                status["gemeldet"][t["name"]] = preis
                meldungen.append(
                    f"{TITEL}\n📉 <b>{t['name']}</b> ist gerade günstig\n"
                    f"Jetzt: <b>{euro(preis)}</b>{uvp_text(preis, t.get('uvp'))}\n"
                    f"Üblich (letzte Tage): {euro(median)} → {euro(median - preis)} weniger\n{link}")
        elif median and preis > median:
            status["gemeldet"].pop(t["name"], None)

    # Gesamtpreise (mit letzten bekannten Preisen, falls ein Teil gerade nicht lesbar war)
    def preis_von(name):
        return status["teile"].get(name, {}).get("preis")

    basis_teile = [t for t in teile if not t.get("variante")]
    fehlen = [t["name"] for t in basis_teile if preis_von(t["name"]) is None]
    basis = sum(preis_von(t["name"]) or 0 for t in basis_teile)
    summen = {}
    for t in teile:
        if t.get("variante") and preis_von(t["name"]) is not None:
            summen[t["variante"]] = basis + preis_von(t["name"])
    for variante, summe in summen.items():
        tiefst = status.setdefault("tiefst_gesamt", {})
        tiefst[variante] = min(tiefst.get(variante, summe), summe)
        ziel = (cfg.get("ziel_gesamt") or {}).get(variante)
        key = "ziel:" + variante
        if ziel and summe <= ziel and not fehlen:
            if status["gemeldet"].get(key) is None or summe <= status["gemeldet"][key] - 20:
                status["gemeldet"][key] = summe
                meldungen.append(f"{TITEL}\n🎯 System mit <b>{variante}</b> kostet jetzt "
                                 f"<b>{euro(summe)}</b> – dein Ziel: {euro(ziel)}")
        elif ziel and summe > ziel:
            status["gemeldet"].pop(key, None)

    if MODUS == "normal":
        meldungen += deals_pruefen(cfg, status)

    for m in meldungen:
        telegram(m)

    # Übersicht jeden Morgen (oder sofort im Status-Modus)
    jetzt = jetzt_wien()
    if MODUS in ("status", "test") or (jetzt.hour >= int(cfg.get("uebersicht_um", 8))
                                       and status["letzte_uebersicht"] != heute):
        if MODUS == "normal":
            status["letzte_uebersicht"] = heute
        zeilen = []
        for t in teile:
            st = status["teile"].get(t["name"], {})
            p = st.get("preis")
            if p is None:
                zeilen.append(f"• {t['teil']}: {t['name']} – noch kein Preis")
                continue
            g = st.get("gestern")
            diff = ""
            if g:
                d = p - g
                diff = " ±0" if abs(d) < 0.5 else f" {'▲' if d > 0 else '▼'}{euro(abs(d))}"
            if t.get("fester_preis") is not None:
                a = st.get("aktuell")
                ref = ""
                if a is not None:
                    d = a - p
                    vgl = "gleich" if abs(d) < 0.5 else f"{'▲' if d > 0 else '▼'}{euro(abs(d))}"
                    ref = f"\n   aktuell {euro(a)} ({vgl})"
                    if t.get("rueckgabe_bis", "") < heute:
                        ref += " – Rückgabe vorbei"
                zeilen.append(f"• {t['teil']}: {t['name']} – bezahlt <b>{euro(p)}</b> ✅"
                              f"{uvp_text(p, t.get('uvp'))}{ref}")
                continue
            zeilen.append(f"• {t['teil']}: {t['name']} – <b>{euro(p)}</b>{diff}{uvp_text(p, t.get('uvp'))}")
        text = f"{TITEL} – Übersicht\n" + "\n".join(zeilen)
        if summen:
            text += "\n\n<b>Gesamtpreis</b>:"
            for variante, summe in summen.items():
                tiefst = status.get("tiefst_gesamt", {}).get(variante)
                text += f"\n• mit {variante}: <b>{euro(summe)}</b> (Tiefstwert bisher {euro(tiefst)})"
            gekauft = sum(float(t["fester_preis"]) for t in teile if t.get("fester_preis") is not None)
            if gekauft:
                for variante, summe in summen.items():
                    text += (f"\n✅ Schon bezahlt: {euro(gekauft)}"
                             f"\n🛒 <b>Noch zu kaufen: {euro(summe - gekauft)}</b>")
                    break
                fix_teile = [t for t in teile if t.get("fester_preis") is not None]
                akt = [status["teile"].get(t["name"], {}).get("aktuell") for t in fix_teile]
                if akt and all(a is not None for a in akt):
                    heute_summe = sum(akt)
                    d = heute_summe - gekauft
                    text += (f"\n📊 Gleiche Teile heute: {euro(heute_summe)} "
                             f"({'▲' if d > 0 else '▼'}{euro(abs(d))} ggü. bezahlt)")
        if fehlen:
            text += "\n\n⚠️ Ohne Preis (fehlt in der Summe): " + ", ".join(fehlen)
        if fehler:
            text += "\n\n⚠️ <b>Nicht lesbar:</b>\n" + "\n".join(fehler)
        if sperre[0] >= 2:
            text += "\n\nGeizhals hat gebremst – fehlende Preise sind vom letzten Lauf."
        telegram(text)

    speichern(STATUS_DATEI, status)
    print(f"Fertig: {len(summen)} Gesamtpreise, {len(meldungen)} Meldungen, {len(fehler)} Probleme.")


if __name__ == "__main__":
    sys.exit(main())
