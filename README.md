# Preisbot

Zwei Bots, die gratis über GitHub Actions laufen und per Telegram melden.

## 9070-Bot (preisbot.py)
- Prüft alle 20 Minuten Geizhals-Preise für RX 9070 und RX 9070 XT.
- Einstellungen: `config.json` (Wunschpreise und Links).
- Workflow: `.github/workflows/preisbot.yml`

## Wiederverkauf-Bot (dealbot.py)
- Beobachtet 13 Produkte auf Geizhals (reihum, ca. stündlich) und die heißen Deals auf Preisjäger und mydealz (alle 30 Minuten).
- Rechnet den Gewinn für willhaben (Abholung) und eBay (Versand) aus.
- Ab 15 € Gewinn und 10 % Marge: Eintrag in `deals.csv`. Ab 40 €: Telegram-Meldung.
- Jeden Abend um 20 Uhr ein Tagesbericht.
- Einstellungen: `dealbot_config.json`
- Workflow: `.github/workflows/dealbot.yml`

## Komplettsystem-Bot (komplettbot.py)
- Beobachtet alle Teile für ein neues System (9800X3D, B850, 32 GB DDR5, 2 TB SSD, 850 W, 360er AIO, Gehäuse) und rechnet den Gesamtpreis mit RX 9070 und RX 9070 XT.
- Alle 3 Stunden, Übersicht jeden Morgen um 8 Uhr, Meldung wenn ein Teil mind. 5 % unter seinem üblichen Preis liegt.
- Einstellungen: `komplett_config.json` (dort kann auch ein Wunsch-Gesamtpreis eingetragen werden)
- Workflow: `.github/workflows/komplettbot.yml`

Alle drei Bots fragen Geizhals nie gleichzeitig ab und zeigen die UVP, wo es eine gibt.

## Tracker-Bot (trackerbot.py)
- Vergleicht stündlich die Geizhals-Preise (AT+DE, alle Farben) für Fitbit Air und Fitbit Edge.
- Meldung, sobald ein Band unter dem Limit liegt, dazu jeden Morgen eine Übersicht.
- Einstellungen: `tracker_config.json` (Limits; `aktiv` auf `false`, sobald gekauft)
- Workflow: `.github/workflows/trackerbot.yml`

## Manuell starten
Actions → Bot auswählen → Run workflow → `test` (Testnachricht) oder `status` (aktueller Stand).
