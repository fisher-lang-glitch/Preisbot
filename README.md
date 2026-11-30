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

## Manuell starten
Actions → Bot auswählen → Run workflow → `test` (Testnachricht) oder `status` (aktueller Stand).
