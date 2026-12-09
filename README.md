# Kraken Trading-Bot (Paper + Live)

## Ohne PC: läuft auf GitHub (kostenlos)
- GitHub Actions startet den Bot alle ~5 Minuten (`.github/workflows/bot.yml`).
  Verspätete Läufe holen verpasste Kerzen nach, es geht also kein Signal verloren.
- Depot, Protokoll und `data.json` liegen im Branch `data`.
- Dashboard über GitHub Pages: `https://DEIN-NAME.github.io/trading-bot/`

Einmalig einrichten (geht alles im Handy-Browser):
1. Repository muss **öffentlich** sein (nur dann sind Actions-Minuten und Pages gratis).
2. Settings → Pages → Source: *Deploy from a branch* → Branch `main`, Ordner `/docs` → Save.
3. Actions → *Trading-Bot (Paper)* → *Run workflow* (startet den ersten Lauf sofort).
4. Paper-Depot zurücksetzen: im Branch `data` die Datei `state_paper.json` löschen.

Hinweis: GitHub pausiert zeitgesteuerte Workflows nach 60 Tagen ohne Aktivität im Repo – dann unter Actions wieder aktivieren.

## Installation
    pip install requests          # für paper/backtest
    pip install ccxt              # nur für den Live-Modus

## Befehle
    python3 bot.py backtest       # Strategie auf den letzten ~2,5 Tagen testen
    python3 bot.py paper          # Live-Kurse, Spielgeld (Strg+C zum Beenden)
    python3 bot.py status         # Depot + letzte Trades anzeigen
    python3 bot.py reset          # Paper-Depot auf Startkapital zurücksetzen

    export KRAKEN_API_KEY=...  KRAKEN_API_SECRET=...
    python3 bot.py live --i-understand-the-risk   # ECHTGELD

## Strategie
EMA 9/21 Crossover mit RSI-Filter, Stop-Loss 1,5×ATR, Take-Profit 3×ATR.
Nur Kaufen/Verkaufen, kein Hebel. Stoppt pro Tag bei −20 % oder +100 %.
Alles einstellbar in `config.json`.

## Dateien
- `state_paper.json` / `state_live.json` – Depotstand (überlebt Neustarts)
- `trades.log` – Protokoll aller Aktionen

## Dashboard
Startet automatisch mit `paper` oder `live`:
- Am PC: http://localhost:8080
- Am Handy (im selben WLAN): die Adresse, die der Bot beim Start anzeigt, z. B. http://192.168.0.23:8080
- Anderer Port: `--port 9000`, ausschalten: `--port 0`
- Windows fragt beim ersten Start evtl. nach der Firewall → "Zulassen" (privates Netzwerk), sonst erreicht das Handy den PC nicht.
