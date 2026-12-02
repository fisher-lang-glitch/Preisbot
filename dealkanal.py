"""Deal-Kanal-Bot: oeffentlicher Telegram-Kanal mit geprueften Gaming-Hardware-Deals.

Getrennt vom privaten Bot. Postet nur, wenn ein Preis ein echter Tiefstwert ist
(gemessen am eigenen Preisverlauf), nicht bei Schein-Rabatten.

Telegram-Ziel:
  KANAL_TOKEN + KANAL_ID gesetzt  -> Posts gehen in den oeffentlichen Kanal
  sonst                           -> Vorschau an den privaten Chat (TELEGRAM_TOKEN/CHAT_ID)
"""
import html
import re
import json
import os
import statistics
import time
from datetime import timedelta

import requests

from dealbot import euro, jetzt_wien, laden, rss_lesen, seite_lesen, speichern

CONFIG = "dealkanal_config.json"
STATE = "dealkanal_state.json"
MODUS = os.environ.get("BOT_MODUS", "normal").strip().lower()

KANAL_TOKEN = os.environ.get("KANAL_TOKEN", "").strip()
KANAL_ID = os.environ.get("KANAL_ID", "").strip() or json.load(open("dealkanal_config.json", encoding="utf-8")).get("kanal_id", "")
PRIV_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
PRIV_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
LIVE = bool(KANAL_TOKEN and KANAL_ID)



def ist_spiel(t, fcfg):
    """True, wenn der Deal ein einzelnes Spiel (oder DLC/Guthaben) ist und keine Hardware."""
    if any(re.search(m, t) for m in fcfg.get("spiel_muster", [])):
        return True
    konsolen = fcfg.get("konsolen_woerter", [])
    andere = [w for w in fcfg["stichwoerter"] if w not in konsolen]
    if any(w in t for w in andere):
        return False  # z. B. Monitor, SSD, Grafikkarte im Titel -> Hardware
    if any(w in t for w in konsolen):
        # Nur Konsolen-Stichwort: als Hardware nur zaehlen, wenn ein Geraete-Wort dabei ist
        return not any(re.search(h, t) for h in fcfg.get("hardware_woerter", []))
    return False

def senden(text, privat=False):
    if privat or not LIVE:
        token, chat = PRIV_TOKEN, PRIV_ID
        if not privat:
            text = "🧪 <i>Vorschau – so würde der Kanal-Post aussehen:</i>\n\n" + text
    else:
        token, chat = KANAL_TOKEN, KANAL_ID
    if not token or not chat:
        print("[Telegram aus]\n" + text)
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data={
            "chat_id": chat, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": "true"}, timeout=20)
        if r.status_code != 200:
            print(f"[Telegram] {r.status_code}: {r.text[:200]}")
        return r.status_code == 200
    except requests.RequestException as e:
        print(f"[Telegram] Fehler: {e}")
        return False


def prozent(a, b):
    return (a / b - 1) * 100


def lesen(produkt, pause, sperre):
    bester, link, fehler = None, None, None
    for u in produkt["urls"]:
        if sperre[0] >= 2:
            return None, None, "pausiert (Geizhals bremst)"
        p, err, war_429 = seite_lesen(u, produkt.get("muss_enthalten"))
        sperre[0] = sperre[0] + 1 if war_429 else 0
        print(f"    {'ok ' if not err else 'ERR'} {p if not err else err} | {u.split('?')[0][-60:]}")
        time.sleep(pause)
        if err:
            fehler = fehler or err
        elif bester is None or p < bester:
            bester, link = p, u
    return bester, link, (None if bester else fehler or "kein Preis")


def whatsapp_vorlage(cfg, st, jetzt):
    """Sucht die 2 besten Preise des Tages und schickt sie dir privat als fertige WhatsApp-Posts."""
    heute = jetzt.strftime("%Y-%m-%d")
    grenze = (jetzt - timedelta(days=30)).strftime("%Y-%m-%d")
    kandidaten = []
    for pr in cfg["produkte"]:
        name = pr["name"]
        preis = st["letzter_preis"].get(name)
        v = st["verlauf"].get(name, {})
        if not preis:
            continue
        frueher = [x for d, x in v.items() if grenze <= d < heute]
        if len(frueher) >= 3:
            ab = prozent(preis, statistics.median(frueher))
            grund = f"📉 {abs(ab):.0f} % unter dem üblichen Preis der letzten 30 Tage"
        elif pr.get("uvp"):
            ab = prozent(preis, pr["uvp"])
            grund = None
        else:
            continue
        kandidaten.append((ab, pr, preis, grund))
    kandidaten.sort(key=lambda k: (k[3] is None, k[0]))  # echte Preisstürze vor UVP-Vergleich
    beste = [k for k in kandidaten if k[0] < (-2 if k[3] else 0)][:2]
    if not beste:
        senden("📲 WhatsApp-Vorlage: heute kein Produkt günstiger als üblich – heute nichts posten.", privat=True)
        return
    senden(f"📲 <b>WhatsApp-Vorlage {jetzt.strftime('%d.%m.')}</b>\n"
           "Die nächsten Nachrichten lange drücken → Kopieren → im WhatsApp-Kanal einfügen.", privat=True)
    for ab, pr, preis, grund in beste:
        link = pr["urls"][0]
        zeilen = [f"🔥 *{pr['name']}* – *{euro(preis)}*"]
        if grund:
            zeilen.append(grund)
        if pr.get("uvp"):
            zeilen.append(f"🏷️ UVP {euro(pr['uvp'])} ({prozent(preis, pr['uvp']):+.0f} %)")
        zeilen.append(f"👉 {link}")
        zeilen.append("Alle Deals live: " + cfg.get("kanal_link", "t.me/…"))
        senden(html.escape("\n".join(zeilen)), privat=True)
        time.sleep(1)


def main():
    cfg = laden(CONFIG, {})
    st = laden(STATE, {"verlauf": {}, "gepostet": {}, "naechstes": 0,
                       "tagesbericht": "", "letzter_preis": {}})
    jetzt = jetzt_wien()
    heute = jetzt.strftime("%Y-%m-%d")
    produkte = cfg["produkte"]
    pause = cfg.get("pause_sekunden", 8)

    if MODUS == "beispiel":
        # Zeigt, wie ein echter Deal-Post aussieht (mit aktuellem Preis, Verlauf nur angenommen)
        pr = produkte[0]
        preis, link, err = lesen(pr, pause, [0])
        preis = preis or 999.0
        link = link or pr["urls"][0]
        tief30, schnitt = round(preis * 1.06, 2), round(preis * 1.09, 2)
        text = (f"🔥 <b>{html.escape(pr['name'])}</b> – <b>{euro(preis)}</b>\n"
                f"📉 Tiefster Preis seit 30 Tagen (vorher {euro(tief30)}, üblich {euro(schnitt)}, "
                f"{prozent(preis, schnitt):+.0f} %)\n")
        if pr.get("uvp"):
            text += f"🏷️ UVP {euro(pr['uvp'])} ({prozent(preis, pr['uvp']):+.0f} %)\n"
        text += (f"🔗 <a href=\"{html.escape(link)}\">Zu den Angeboten</a>\n"
                 f"#{pr['kategorie'].replace(' ', '')}")
        senden("🧪 <i>BEISPIEL – Preis echt, Verlauf nur angenommen:</i>\n\n" + text, privat=True)
        deals, _ = rss_lesen(cfg["feeds"]["urls"][0])
        for d in deals or []:
            t = d["titel"].lower()
            if any(w in t for w in cfg["feeds"]["stichwoerter"]):
                preis_t = f"<b>{euro(d['preis'])}</b>" if d.get("preis") else "Preis siehe Deal"
                bei = f" bei {html.escape(d['haendler'])}" if d.get("haendler") else ""
                senden("🧪 <i>BEISPIEL Community-Deal (echter aktueller Deal):</i>\n\n"
                       f"⚡ <b>{html.escape(d['titel'])}</b>\n💶 {preis_t}{bei}\n🏷️ UVP und Details im Deal\n"
                       f"🔗 <a href=\"{html.escape(d['link'])}\">Zum Deal</a>\n#CommunityDeal", privat=True)
                break
        whatsapp_vorlage(cfg, st, jetzt)
        return

    if MODUS == "willkommen":
        if not LIVE:
            senden("⚠️ Kanal nicht erreichbar: KANAL_TOKEN fehlt.", privat=True)
            return
        senden(cfg["willkommen"])
        senden("✅ Willkommens-Post ist im Kanal.", privat=True)
        return

    if MODUS == "whatsapp":
        whatsapp_vorlage(cfg, st, jetzt)
        return

    # Rotation: pro Lauf nur einen Teil der Produkte lesen (schont Geizhals)
    n = cfg.get("produkte_pro_lauf", len(produkte))
    start = st.get("naechstes", 0) % len(produkte)
    auswahl = [produkte[(start + i) % len(produkte)] for i in range(min(n, len(produkte)))]
    if MODUS in ("status", "test"):
        auswahl = produkte
    st["naechstes"] = (start + len(auswahl)) % len(produkte)

    sperre = [0]
    posts, fehler = [], []
    darf_posten = cfg["posten_von"] <= jetzt.hour < cfg["posten_bis"]
    for pr in auswahl:
        name = pr["name"]
        print(f"  {name}")
        preis, link, err = lesen(pr, pause, sperre)
        if err:
            fehler.append(f"{name}: {err}")
            continue
        st["letzter_preis"][name] = preis
        v = st["verlauf"].setdefault(name, {})
        frueher = {d: p for d, p in v.items() if d != heute}
        v[heute] = round(min(preis, v.get(heute, preis)), 2)

        # nur die letzten 30 Tage zum Vergleich
        grenze = (jetzt - timedelta(days=30)).strftime("%Y-%m-%d")
        werte = [p for d, p in sorted(frueher.items()) if d >= grenze]
        if len(werte) < cfg["mindest_tage_verlauf"]:
            continue
        tief30, schnitt = min(werte), statistics.median(werte)
        ist_tief = preis <= tief30 * (1 - cfg["neues_tief_ab_prozent"] / 100)
        unter_schnitt = prozent(preis, schnitt) <= -cfg["unter_schnitt_ab_prozent"]
        if not (ist_tief and unter_schnitt):
            continue

        alt = st["gepostet"].get(name)
        if alt and preis > alt["preis"] * (1 - cfg["erneut_posten_ab_prozent"] / 100):
            continue  # schon gepostet, nicht genug billiger
        if not darf_posten:
            continue  # nachts nicht posten; der naechste Lauf findet den Deal erneut

        zeilen = [
            f"🔥 <b>{html.escape(name)}</b> – <b>{euro(preis)}</b>",
            f"📉 Tiefster Preis seit 30 Tagen (vorher {euro(tief30)}, üblich {euro(schnitt)}, "
            f"{prozent(preis, schnitt):+.0f} %)",
        ]
        if pr.get("uvp"):
            zeilen.append(f"🏷️ UVP {euro(pr['uvp'])} ({prozent(preis, pr['uvp']):+.0f} %)")
        else:
            zeilen.append("🏷️ UVP: keine einheitliche (Sammelprodukt mehrerer Marken)")
        zeilen.append(f"🔗 <a href=\"{html.escape(link)}\">Zu den Angeboten</a>")
        zeilen.append(f"#{pr['kategorie'].replace(' ', '')}")
        posts.append("\n".join(zeilen))
        st["gepostet"][name] = {"preis": preis, "datum": heute}

    # Zweite Quelle: Community-Deals (Preisjaeger/mydealz), nur Technik
    fcfg = cfg.get("feeds", {})
    gesehen = st.setdefault("feed_gesehen", [])
    erster_lauf = not gesehen
    neue = []
    for url in fcfg.get("urls", []):
        deals, err = rss_lesen(url)
        if err:
            fehler.append(f"Feed {url.split('/')[2]}: {err}")
            continue
        quelle = "Preisjäger" if "preisjaeger" in url else "mydealz"
        for d in deals:
            if d["guid"] in gesehen:
                continue
            gesehen.append(d["guid"])
            t = d["titel"].lower()
            if not any(w in t for w in fcfg["stichwoerter"]) or any(w in t for w in fcfg["ausschliessen"]):
                continue
            if ist_spiel(t, fcfg):
                continue
            neue.append((d, quelle))
    st["feed_gesehen"] = gesehen[-800:]
    if not erster_lauf and darf_posten:
        for d, quelle in neue[: fcfg.get("max_pro_lauf", 3)]:
            preis = f"<b>{euro(d['preis'])}</b>" if d.get("preis") else "Preis siehe Deal"
            bei = f" bei {html.escape(d['haendler'])}" if d.get("haendler") else ""
            posts.append(f"⚡ <b>{html.escape(d['titel'])}</b>\n💶 {preis}{bei}\n"
                         f"🏷️ UVP und Details im Deal\n"
                         f"🔗 <a href=\"{html.escape(d['link'])}\">Zum Deal</a>\n#CommunityDeal")

    for p in posts:
        senden(p)
        time.sleep(2)

    # Tagesbericht: Marktlage aller Produkte (einmal am Abend)
    bericht_faellig = jetzt.hour >= cfg["tagesbericht_um"] and st.get("tagesbericht") != heute
    if bericht_faellig or MODUS in ("status", "test"):
        gestern = (jetzt - timedelta(days=1)).strftime("%Y-%m-%d")
        gruppen = {}
        for pr in produkte:
            p = st["letzter_preis"].get(pr["name"])
            if not p:
                continue
            v = st["verlauf"].get(pr["name"], {})
            trend = ""
            if gestern in v:
                d = prozent(p, v[gestern])
                trend = " ▲" if d > 0.5 else (" ▼" if d < -0.5 else " ＝")
            uvp = f" (UVP {euro(pr['uvp'])})" if pr.get("uvp") else " (UVP: Sammelprodukt)"
            gruppen.setdefault(pr["kategorie"], []).append(
                f"• {html.escape(pr['name'])}: {euro(p)}{trend}{uvp}")
        if gruppen:
            text = f"📊 <b>Marktlage {jetzt.strftime('%d.%m.')}</b> – günstigster Preis je Produkt\n"
            for k, z in gruppen.items():
                text += f"\n<b>{html.escape(k)}</b>\n" + "\n".join(z) + "\n"
            text += "\n▲▼ = gegenüber gestern"
            senden(text)
        if bericht_faellig:
            st["tagesbericht"] = heute

    wa_um = cfg.get("whatsapp_um")
    if wa_um is not None and jetzt.hour >= wa_um and st.get("whatsapp") != heute:
        whatsapp_vorlage(cfg, st, jetzt)
        st["whatsapp"] = heute

    if fehler:
        print("Fehler:", fehler)
        if MODUS in ("status", "test"):
            senden("⚠️ Deal-Kanal: nicht lesbar\n" + "\n".join(f"• {html.escape(f)}" for f in fehler),
                   privat=True)
    speichern(STATE, st)


if __name__ == "__main__":
    main()
