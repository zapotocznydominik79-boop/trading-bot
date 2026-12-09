"""Kleiner Web-Server fürs Dashboard (nur Python-Standardbibliothek)."""
import json, os, socket, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))

def snapshot(broker, cfg, live, here):
    s = broker.s
    price = live["price"]
    candles, sigs = live["candles"][-150:], live["sigs"][-150:]
    try:
        with open(os.path.join(here, "trades.log")) as f:
            logs = f.readlines()[-40:]
    except FileNotFoundError:
        logs = []
    eq = broker.equity(price) if price else None
    return {
        "mode": live["mode"], "pair": cfg["pair"], "interval": cfg["interval_minutes"],
        "updated": live["updated"], "price": price,
        "start_capital": cfg["start_capital_eur"],
        "equity": eq, "day_start": s.get("day_start"), "halted": s.get("halted", False),
        "eur": s["eur"], "btc": s["btc"], "entry": s["entry"], "stop": s["stop"], "target": s["target"],
        "risk": cfg["risk"],
        "candles": [{"t": c["t"], "c": c["c"], "h": c["h"], "l": c["l"],
                     "ef": g["ef"], "es": g["es"], "rsi": g["rsi"]} for c, g in zip(candles, sigs)],
        "trades": s["trades"][-50:],
        "equity_history": s.get("equity_history", [])[-600:],
        "logs": [l.rstrip() for l in logs],
    }

def lan_ip():
    try:
        x = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); x.connect(("10.255.255.255", 1))
        ip = x.getsockname()[0]; x.close(); return ip
    except Exception:
        return "127.0.0.1"

def start(port, get_data):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path.startswith("/api/data"):
                body, ctype = json.dumps(get_data()).encode(), "application/json"
            elif self.path in ("/", "/index.html"):
                body, ctype = open(os.path.join(HERE, "docs", "index.html"), "rb").read(), "text/html; charset=utf-8"
            else:
                self.send_error(404); return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers(); self.wfile.write(body)
    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Dashboard: http://localhost:{port}   (Handy im selben WLAN: http://{lan_ip()}:{port})", flush=True)
