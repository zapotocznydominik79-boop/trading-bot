#!/usr/bin/env python3
"""
Trading-Bot (Kraken) mit drei Modi:
  backtest : Strategie auf historischen Kerzen testen
  paper    : Live-Kurse, aber nur Spielgeld (Standard)
  live     : Echte Orders über Kraken (braucht API-Schlüssel + --i-understand-the-risk)

Strategie: EMA-Crossover (schnell/langsam) mit RSI-Filter,
Stop-Loss und Take-Profit auf Basis der ATR (Volatilität).
Nur Long (kaufen/verkaufen), kein Hebel.
"""
import argparse, json, os, sys, time
from datetime import datetime, timezone
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
KRAKEN = "https://api.kraken.com/0/public"

def log(msg, ts=None):
    when = datetime.fromtimestamp(ts) if ts else datetime.now()
    line = f"[{when.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(os.path.join(HERE, "trades.log"), "a") as f:
        f.write(line + "\n")

LIVE = {"candles": [], "sigs": [], "price": None, "updated": None, "mode": None}

# ---------------------------------------------------------------- Marktdaten
def fetch_candles(pair, interval):
    """Liefert bis zu 720 Kerzen: Liste von dicts (t, o, h, l, c)."""
    r = requests.get(f"{KRAKEN}/OHLC", params={"pair": pair, "interval": interval}, timeout=15)
    r.raise_for_status()
    data = r.json()
    if data["error"]:
        raise RuntimeError(data["error"])
    key = next(k for k in data["result"] if k != "last")
    return [{"t": int(c[0]), "o": float(c[1]), "h": float(c[2]),
             "l": float(c[3]), "c": float(c[4])} for c in data["result"][key]]

# ---------------------------------------------------------------- Indikatoren
def ema(values, n):
    k, out = 2 / (n + 1), []
    for i, v in enumerate(values):
        out.append(v if i == 0 else v * k + out[-1] * (1 - k))
    return out

def rsi(closes, n):
    out = [50.0] * len(closes)
    gain = loss = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g, l = max(d, 0), max(-d, 0)
        if i <= n:
            gain += g / n; loss += l / n
        else:
            gain = (gain * (n - 1) + g) / n; loss = (loss * (n - 1) + l) / n
        if i >= n:
            out[i] = 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)
    return out

def atr(candles, n):
    trs = [candles[0]["h"] - candles[0]["l"]]
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i - 1]["c"]
        trs.append(max(c["h"] - c["l"], abs(c["h"] - p), abs(c["l"] - p)))
    return ema(trs, n)

def signals(candles, s):
    closes = [c["c"] for c in candles]
    f, sl = ema(closes, s["ema_fast"]), ema(closes, s["ema_slow"])
    r, a = rsi(closes, s["rsi_period"]), atr(candles, s["atr_period"])
    out = []
    for i in range(len(candles)):
        sig = None
        if i > s["ema_slow"]:
            if f[i - 1] <= sl[i - 1] and f[i] > sl[i] and r[i] < s["rsi_buy_max"]:
                sig = "BUY"
            elif f[i - 1] >= sl[i - 1] and f[i] < sl[i] and r[i] > s["rsi_sell_min"]:
                sig = "SELL"
        out.append({"signal": sig, "atr": a[i], "rsi": r[i], "ef": f[i], "es": sl[i]})
    return out

# ---------------------------------------------------------------- Broker
class PaperBroker:
    def __init__(self, cfg, state_file):
        self.fee = cfg["fee_rate"]
        self.state_file = state_file
        self.s = {"eur": cfg["start_capital_eur"], "btc": 0.0, "entry": None,
                  "stop": None, "target": None, "day": None, "day_start": None,
                  "trades": []}
        if state_file and os.path.exists(state_file):
            self.s.update(json.load(open(state_file)))

    def save(self):
        if self.state_file:
            json.dump(self.s, open(self.state_file, "w"), indent=2)

    def equity(self, price):
        return self.s["eur"] + self.s["btc"] * price

    def buy(self, price, pct, stop, target, ts):
        spend = self.s["eur"] * pct / 100
        if spend <= 0.01: return
        qty = spend * (1 - self.fee) / price
        self.s.update(eur=self.s["eur"] - spend, btc=self.s["btc"] + qty,
                      entry=price, stop=stop, target=target)
        self.s["trades"].append({"t": ts, "side": "BUY", "price": price, "eur": spend})
        self.save()
        return qty

    def sell(self, price, reason, ts):
        if self.s["btc"] <= 0: return
        got = self.s["btc"] * price * (1 - self.fee)
        pnl = (price / self.s["entry"] - 1) * 100 if self.s["entry"] else 0
        self.s["trades"].append({"t": ts, "side": "SELL", "price": price, "eur": got,
                                 "reason": reason, "pnl_pct": round(pnl, 2)})
        self.s.update(eur=self.s["eur"] + got, btc=0.0, entry=None, stop=None, target=None)
        self.save()
        return got, pnl

class LiveBroker(PaperBroker):
    """Echte Orders via ccxt. Kontostand kommt von der Börse."""
    def __init__(self, cfg, state_file):
        super().__init__(cfg, state_file)
        import ccxt
        key, secret = os.environ.get("KRAKEN_API_KEY"), os.environ.get("KRAKEN_API_SECRET")
        if not key or not secret:
            sys.exit("KRAKEN_API_KEY und KRAKEN_API_SECRET als Umgebungsvariablen setzen.")
        self.ex = ccxt.kraken({"apiKey": key, "secret": secret, "enableRateLimit": True})
        self.symbol = "BTC/EUR"
        self.min_order = cfg["live"]["min_order_eur"]
        self.sync()

    def sync(self):
        b = self.ex.fetch_balance()
        self.s["eur"] = float(b["total"].get("EUR", 0) or 0)
        self.s["btc"] = float(b["total"].get("BTC", 0) or 0)

    def buy(self, price, pct, stop, target, ts):
        self.sync()
        spend = self.s["eur"] * pct / 100
        if spend < self.min_order:
            log(f"Order zu klein ({spend:.2f} € < {self.min_order} €), übersprungen."); return
        qty = self.ex.amount_to_precision(self.symbol, spend * (1 - self.fee) / price)
        self.ex.create_market_buy_order(self.symbol, float(qty))
        self.sync()
        self.s.update(entry=price, stop=stop, target=target)
        self.s["trades"].append({"t": ts, "side": "BUY", "price": price, "eur": spend})
        self.save()
        return qty

    def sell(self, price, reason, ts):
        self.sync()
        if self.s["btc"] <= 0: return
        qty = self.ex.amount_to_precision(self.symbol, self.s["btc"])
        self.ex.create_market_sell_order(self.symbol, float(qty))
        pnl = (price / self.s["entry"] - 1) * 100 if self.s["entry"] else 0
        before = self.s["eur"]
        self.sync()
        got = self.s["eur"] - before
        self.s["trades"].append({"t": ts, "side": "SELL", "price": price, "eur": got,
                                 "reason": reason, "pnl_pct": round(pnl, 2)})
        self.s.update(entry=None, stop=None, target=None)
        self.save()
        return got, pnl

# ---------------------------------------------------------------- Logik pro Kerze
def step(broker, candle, sig, cfg, quiet=False):
    """Verarbeitet eine abgeschlossene Kerze. Gibt False zurück, wenn der Tag beendet ist."""
    s, st, risk = broker.s, cfg["strategy"], cfg["risk"]
    price, ts = candle["c"], candle["t"]
    day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
    say = (lambda m: None) if quiet else (lambda m: log(m, ts + cfg["interval_minutes"] * 60))

    if s["day"] != day:
        s["day"], s["day_start"] = day, broker.equity(price)
        s["halted"] = False
    if s.get("halted"):
        return False

    # Stop-Loss / Take-Profit (anhand von Hoch/Tief der Kerze)
    if s["btc"] > 0:
        if candle["l"] <= s["stop"]:
            sp = s["stop"]; got, pnl = broker.sell(sp, "STOP-LOSS", ts); say(f"STOP-LOSS @ {sp:.1f}  {pnl:+.2f}%")
        elif candle["h"] >= s["target"]:
            tp = s["target"]; got, pnl = broker.sell(tp, "TAKE-PROFIT", ts); say(f"TAKE-PROFIT @ {tp:.1f}  {pnl:+.2f}%")
        elif sig["signal"] == "SELL":
            got, pnl = broker.sell(price, "SIGNAL", ts); say(f"VERKAUF @ {price:.1f}  {pnl:+.2f}%")
    elif sig["signal"] == "BUY":
        stop = price - st["stop_loss_atr"] * sig["atr"]
        target = price + st["take_profit_atr"] * sig["atr"]
        if broker.buy(price, risk["position_size_pct"], stop, target, ts):
            say(f"KAUF @ {price:.1f}  SL {stop:.1f}  TP {target:.1f}  RSI {sig['rsi']:.0f}")

    # Tageslimits
    eq = broker.equity(price)
    change = (eq / s["day_start"] - 1) * 100
    if change <= -risk["max_daily_loss_pct"] or change >= risk["daily_target_pct"]:
        if s["btc"] > 0: broker.sell(price, "TAGESLIMIT", ts)
        s["halted"] = True; broker.save()
        say(f"Tageslimit erreicht ({change:+.1f}%). Handel pausiert bis morgen (UTC).")
        return False
    return True

# ---------------------------------------------------------------- Modi
def backtest(cfg):
    candles = fetch_candles(cfg["pair"], cfg["interval_minutes"])
    sigs = signals(candles, cfg["strategy"])
    b = PaperBroker(cfg, None)
    days = {}
    for c, sg in zip(candles, sigs):
        step(b, c, sg, cfg, quiet=True)
        d = b.s["day"]; days.setdefault(d, [b.s["day_start"], 0])
        days[d][1] = b.equity(c["c"])
    final = b.equity(candles[-1]["c"])
    sells = [t for t in b.s["trades"] if t["side"] == "SELL"]
    wins = sum(1 for t in sells if t["pnl_pct"] > 0)
    hold = (candles[-1]["c"] / candles[0]["c"] - 1) * 100
    start = cfg["start_capital_eur"]
    first = datetime.fromtimestamp(candles[0]["t"]).strftime("%d.%m. %H:%M")
    last = datetime.fromtimestamp(candles[-1]["t"]).strftime("%d.%m. %H:%M")
    print(f"\nBacktest {cfg['pair']}  {cfg['interval_minutes']}-Min-Kerzen  {first} – {last}")
    print(f"Start: {start:.2f} €   Ende: {final:.2f} €   ({(final/start-1)*100:+.2f}%)")
    print(f"Nur halten (Buy & Hold): {hold:+.2f}%")
    print(f"Trades: {len(sells)}   Gewinner: {wins}   Verlierer: {len(sells)-wins}")
    print("\nPro Tag:")
    for d, (s0, s1) in days.items():
        print(f"  {d}: {s0:7.2f} € → {s1:7.2f} €  ({(s1/s0-1)*100:+6.2f}%)")
    print("\nZiel +100% an einem Tag erreicht:",
          sum(1 for s0, s1 in days.values() if s1 >= 2 * s0), "von", len(days), "Tagen")

def run(cfg, live, port=None):
    state = os.path.join(HERE, "state_live.json" if live else "state_paper.json")
    b = LiveBroker(cfg, state) if live else PaperBroker(cfg, state)
    mode = "LIVE (ECHTGELD)" if live else "PAPER (Spielgeld)"
    LIVE["mode"] = "live" if live else "paper"
    log(f"Bot gestartet – {mode} – {cfg['pair']} – {cfg['interval_minutes']}-Min-Kerzen")
    if port:
        import dashboard
        dashboard.start(port, lambda: dashboard.snapshot(b, cfg, LIVE, HERE))
    last_t = b.s.get("last_candle", 0)
    while True:
        try:
            candles = fetch_candles(cfg["pair"], cfg["interval_minutes"])
            closed = candles[:-1]                    # letzte Kerze läuft noch
            sigs = signals(closed, cfg["strategy"])
            c, sg = closed[-1], sigs[-1]
            LIVE.update(candles=candles, sigs=signals(candles, cfg["strategy"]),
                        price=candles[-1]["c"], updated=time.time())
            if c["t"] > last_t:
                last_t = b.s["last_candle"] = c["t"]
                step(b, c, sg, cfg)
                hist = b.s.setdefault("equity_history", [])
                hist.append([c["t"], round(b.equity(c["c"]), 4)])
                del hist[:-2000]
                b.save()
                price = candles[-1]["c"]
                eq = b.equity(price)
                day = (eq / b.s["day_start"] - 1) * 100 if b.s.get("day_start") else 0
                pos = f"BTC {b.s['btc']:.6f} (SL {b.s['stop']:.0f} / TP {b.s['target']:.0f})" if b.s["btc"] > 0 else "keine Position"
                log(f"Kurs {price:.1f} €  RSI {sg['rsi']:.0f}  Depot {eq:.2f} €  heute {day:+.2f}%  {pos}")
        except KeyboardInterrupt:
            raise
        except Exception as e:
            log(f"Fehler: {e} – neuer Versuch in 30 s")
            time.sleep(30); continue
        time.sleep(30)

def tick(cfg, state_dir):
    """Ein Durchlauf für zeitgesteuerte Ausführung (z. B. GitHub Actions).
    Verarbeitet alle seit dem letzten Lauf abgeschlossenen Kerzen und schreibt data.json."""
    global HERE
    os.makedirs(state_dir, exist_ok=True)
    HERE = state_dir                                   # trades.log landet im Datenordner
    b = PaperBroker(cfg, os.path.join(state_dir, "state_paper.json"))
    LIVE["mode"] = "paper"
    candles = fetch_candles(cfg["pair"], cfg["interval_minutes"])
    closed = candles[:-1]
    sigs = signals(closed, cfg["strategy"])
    last_t = b.s.get("last_candle")
    if not last_t:                                     # erster Lauf: ab jetzt handeln
        last_t = closed[-2]["t"]
        log(f"Bot gestartet – PAPER (Spielgeld) – {cfg['pair']} – {cfg['interval_minutes']}-Min-Kerzen")
    new = [(c, g) for c, g in zip(closed, sigs) if c["t"] > last_t]
    hist = b.s.setdefault("equity_history", [])
    for c, g in new:
        step(b, c, g, cfg)
        hist.append([c["t"], round(b.equity(c["c"]), 4)])
        b.s["last_candle"] = c["t"]
    del hist[:-2000]
    b.save()
    price = candles[-1]["c"]
    LIVE.update(candles=candles, sigs=signals(candles, cfg["strategy"]), price=price, updated=time.time())
    if new:
        eq = b.equity(price)
        day = (eq / b.s["day_start"] - 1) * 100 if b.s.get("day_start") else 0
        log(f"{len(new)} neue Kerze(n) · Kurs {price:.1f} €  RSI {new[-1][1]['rsi']:.0f}  Depot {eq:.2f} €  heute {day:+.2f}%")
    lp = os.path.join(state_dir, "trades.log")         # Protokoll kurz halten
    if os.path.exists(lp):
        lines = open(lp).readlines()[-500:]
        open(lp, "w").writelines(lines)
    import dashboard
    json.dump(dashboard.snapshot(b, cfg, LIVE, state_dir), open(os.path.join(state_dir, "data.json"), "w"))

def status():
    for name in ("state_paper.json", "state_live.json"):
        p = os.path.join(HERE, name)
        if not os.path.exists(p): continue
        s = json.load(open(p))
        price = fetch_candles("XBTEUR", 1)[-1]["c"]
        eq = s["eur"] + s["btc"] * price
        print(f"{name}: EUR {s['eur']:.2f}  BTC {s['btc']:.6f}  Depotwert {eq:.2f} €  Trades {len(s['trades'])}")
        for t in s["trades"][-10:]:
            when = datetime.fromtimestamp(t["t"]).strftime("%d.%m. %H:%M")
            extra = f"  {t.get('reason','')} {t.get('pnl_pct','')}%" if t["side"] == "SELL" else ""
            print(f"   {when}  {t['side']:4}  @ {t['price']:.1f}  {t['eur']:.2f} €{extra}")

def main():
    ap = argparse.ArgumentParser(description="Kraken Trading-Bot")
    ap.add_argument("mode", choices=["backtest", "paper", "live", "status", "reset", "tick"])
    ap.add_argument("--state-dir", default=os.path.join(HERE, "data"))
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--i-understand-the-risk", action="store_true")
    ap.add_argument("--port", type=int, default=8080, help="Port fürs Dashboard (0 = aus)")
    a = ap.parse_args()
    cfg = json.load(open(a.config))
    if a.mode == "backtest": backtest(cfg)
    elif a.mode == "paper": run(cfg, live=False, port=a.port)
    elif a.mode == "status": status()
    elif a.mode == "tick": tick(cfg, a.state_dir)
    elif a.mode == "reset":
        p = os.path.join(HERE, "state_paper.json")
        if os.path.exists(p): os.remove(p)
        print("Paper-Depot zurückgesetzt.")
    elif a.mode == "live":
        if not a.i_understand_the_risk:
            sys.exit("Live-Modus handelt mit echtem Geld. Starte mit --i-understand-the-risk.")
        run(cfg, live=True, port=a.port)

if __name__ == "__main__":
    try: main()
    except KeyboardInterrupt: print("\nBeendet.")
