#!/usr/bin/env python3
"""DCA Elf — a personal agent that lives on a Fly.io Sprite.

Built during Fly.io Hack-mas 2026 (Dec 26, 2026 – Jan 1, 2027).

The story: a Shanghai office worker dollar-cost-averages into a global ETF
twice a month and hunts ¥0.01 penny deals the rest of the time. This elf
keeps both habits on rails:

  * Market snapshot for VT / SHV (public Yahoo Finance quotes, no key).
  * Next DCA dates (the 5th and 25th) with a countdown, so payday money
    gets invested before it gets spent.
  * Fresh ¥0.01 deal posts from a public Chinese deal aggregator API.
  * A chat brain through the Sprites **OpenRouter connector**: the API key
    lives in the connector, never on this Sprite. The elf discovers the
    gateway at runtime with `sprite-env connectors find openrouter` and
    calls it with no Authorization header. If the connector is not set up
    yet, a deterministic rules engine answers from the same live data and
    the UI shows the connector's own next_step hint.

Stdlib only. Run:  python3 app.py   (PORT env, default 8080)
"""
import csv
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8080"))
MODEL = os.environ.get("OPENROUTER_MODEL", "openai/gpt-4o-mini")
DCA_DAYS = [int(d) for d in os.environ.get("DCA_DAYS", "5,25").split(",") if d.strip()]
UA = {"User-Agent": "dca-elf/1.0 (+https://fly.io/hackmas)"}
CACHE = {}
CACHE_LOCK = threading.Lock()
ASK_LOG = []  # timestamps, to keep connector spend tiny on the free plan
ASK_LIMIT_PER_HOUR = 30


def cached(key, ttl, fn):
    now = time.time()
    with CACHE_LOCK:
        hit = CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = fn()
    with CACHE_LOCK:
        CACHE[key] = (now, value)
    return value


def fetch_text(url, timeout=12):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def fetch_json(url, timeout=12):
    return json.loads(fetch_text(url, timeout))


# ---------------------------------------------------------------- market ---
def quote(symbol):
    """Latest quote from Yahoo Finance's public chart endpoint (no key),
    with Stooq's public CSV as fallback."""
    try:
        data = fetch_json(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
            "?range=5d&interval=1d")
        meta = data["chart"]["result"][0]["meta"]
        price = float(meta["regularMarketPrice"])
        prev = float(meta.get("chartPreviousClose") or price)
        ts = meta.get("regularMarketTime")
        return {
            "symbol": symbol,
            "close": round(price, 2),
            "change_pct": round((price - prev) / prev * 100, 2) if prev else None,
            "date": datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
                    if ts else None,
        }
    except Exception:
        url = f"https://stooq.com/q/l/?s={symbol.lower()}.us&f=sd2t2ohlcv&h&e=csv"
        rows = list(csv.DictReader(io.StringIO(fetch_text(url))))
        if not rows or rows[0].get("Close") in (None, "N/D"):
            raise ValueError("no quote")
        r = rows[0]
        close, open_ = float(r["Close"]), float(r["Open"])
        return {
            "symbol": symbol,
            "close": close,
            "change_pct": round((close - open_) / open_ * 100, 2) if open_ else None,
            "date": r.get("Date"),
        }


def market():
    out = []
    for sym in ("VT", "SHV"):
        try:
            out.append(quote(sym))
        except Exception as e:  # keep the brief alive if one feed hiccups
            out.append({"symbol": sym, "error": type(e).__name__})
    return out


# ------------------------------------------------------------------- dca ---
def next_dca(today=None):
    today = today or date.today()
    upcoming = []
    for offset in range(0, 62):
        d = today + timedelta(days=offset)
        if d.day in DCA_DAYS:
            upcoming.append({"date": d.isoformat(), "in_days": offset,
                             "weekday": d.strftime("%a")})
        if len(upcoming) == 3:
            break
    return upcoming


# ------------------------------------------------------------- penny deals --
DEAL_API = "https://new.xianbao.fun/api/v1"
PLATFORMS = ["淘宝", "天猫", "京东", "拼多多"]


def penny_deals():
    """¥0.01 deal posts from Xianbaoku's public read-only API (no login)."""
    deals, seen = [], set()
    for plat in PLATFORMS:
        q = urllib.parse.urlencode({"q": plat, "mxp": "0.01", "limit": "10"})
        try:
            data = fetch_json(f"{DEAL_API}/search?{q}", timeout=10)
        except Exception:
            continue
        for it in (data.get("data") or {}).get("items") or []:
            price = it.get("price")
            title = re.sub(r"\s+", " ", str(it.get("title") or "")).strip()
            url = str(it.get("url") or "")
            if price is None or float(price) > 0.01 or not title or url in seen:
                continue
            seen.add(url)
            deals.append({"platform": plat, "title": title[:110],
                          "price_cny": float(price), "url": url,
                          "published": it.get("published_text") or ""})
        if len(deals) >= 8:
            break
    return deals[:8]


# ------------------------------------------------------- sprites connector --
def discover_connector(provider="openrouter"):
    """Ask the Sprite which connectors it may use. No credential involved:
    sprite-env returns a gateway URL; the gateway attaches the stored key."""
    override = os.environ.get(f"{provider.upper()}_GATEWAY_BASE_URL")
    if override:
        return {"match": "connected", "provider": provider,
                "gateway_base_url": override.rstrip("/"), "source": "env override"}
    exe = shutil.which("sprite-env") or ("/.sprite/bin/sprite-env"
                                         if os.path.exists("/.sprite/bin/sprite-env") else None)
    if not exe:
        return {"match": "unavailable", "provider": provider,
                "next_step": "Not running on a Sprite (no sprite-env); "
                             "the rules engine answers locally."}
    try:
        proc = subprocess.run([exe, "connectors", "find", provider],
                              capture_output=True, text=True, timeout=20)
        data = json.loads(proc.stdout)
    except Exception as e:
        return {"match": "error", "provider": provider,
                "next_step": f"connector discovery failed: {type(e).__name__}"}
    conn = data.get("connector") or {}
    return {"match": data.get("match"), "provider": provider,
            "gateway_base_url": conn.get("gateway_base_url"),
            "usage_snippet": conn.get("usage_snippet"),
            "next_step": data.get("next_step")}


def brief():
    return cached("brief", 300, lambda: {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "market": market(),
        "next_dca": next_dca(),
        "penny_deals": penny_deals(),
        "connector": {k: v for k, v in discover_connector().items()
                      if k != "gateway_base_url"},
    })


def rules_answer(question, b):
    q = question.lower()
    vt = next((m for m in b["market"] if m["symbol"] == "VT"), {})
    dca = b["next_dca"][0] if b["next_dca"] else {}
    deals = b["penny_deals"]
    if any(w in q for w in ("deal", "penny", "0.01", "羊毛", "线报", "便宜")):
        if deals:
            lines = [f"• [{d['platform']}] {d['title']}" for d in deals[:4]]
            return ("Fresh ¥0.01 posts I just fetched:\n" + "\n".join(lines) +
                    "\nHeadline price ≠ checkout price — check before you tap.")
        return "No fresh ¥0.01 posts reached me just now; the aggregator may be slow. Try again in a few minutes."
    if any(w in q for w in ("dca", "定投", "buy", "买", "when", "什么时候")):
        return (f"Next DCA day: {dca.get('date')} ({dca.get('weekday')}), "
                f"{dca.get('in_days')} day(s) away. VT last close "
                f"${vt.get('close', '—')}. The rule is boring on purpose: "
                "same days every month, no timing, no panic.")
    if any(w in q for w in ("vt", "shv", "price", "价格", "market", "行情")):
        parts = [f"{m['symbol']} ${m['close']} ({m['change_pct']:+.2f}% vs prev close, {m['date']})"
                 if "close" in m else f"{m['symbol']} unavailable"
                 for m in b["market"]]
        return "Market snapshot: " + " · ".join(parts) + ". VT is the growth engine; SHV is the emergency cushion."
    return (f"I'm the DCA Elf. Next buy day {dca.get('date')} "
            f"({dca.get('in_days')}d away), VT ${vt.get('close', '—')}, "
            f"and I found {len(deals)} fresh ¥0.01 deal post(s). "
            "Ask me about DCA dates, prices, or penny deals.")


def llm_answer(question, b):
    """Chat through the Sprites OpenRouter connector. No Authorization
    header: the gateway identifies this Sprite and attaches the key."""
    conn = discover_connector()
    if conn.get("match") != "connected" or not conn.get("gateway_base_url"):
        return None, conn
    now = time.time()
    ASK_LOG[:] = [t for t in ASK_LOG if now - t < 3600]
    if len(ASK_LOG) >= ASK_LIMIT_PER_HOUR:
        return None, conn
    context = json.dumps({k: b[k] for k in ("market", "next_dca", "penny_deals")},
                         ensure_ascii=False)
    payload = {
        "model": MODEL,
        "max_tokens": 220,
        "messages": [
            {"role": "system",
             "content": "You are DCA Elf, a cheerful personal agent living on a "
                        "Fly.io Sprite. You help a Shanghai office worker who "
                        "dollar-cost-averages into a global ETF twice a month "
                        "and hunts ¥0.01 penny deals. Answer in the user's "
                        "language, briefly, using only the live data provided. "
                        "No financial advice beyond 'stick to the plan'. "
                        f"Live data: {context}"},
            {"role": "user", "content": question[:500]},
        ],
    }
    base = conn["gateway_base_url"].rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **UA}, method="POST")
    with urllib.request.urlopen(req, timeout=45) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    ASK_LOG.append(now)
    return data["choices"][0]["message"]["content"].strip(), conn


def ask(question):
    b = brief()
    try:
        answer, conn = llm_answer(question, b)
    except Exception:
        answer, conn = None, discover_connector()
    if answer:
        return {"answer": answer, "brain": f"OpenRouter via Sprites connector ({MODEL})",
                "connector_match": conn.get("match")}
    return {"answer": rules_answer(question, b),
            "brain": "rules engine (connector not connected yet)",
            "connector_match": conn.get("match"),
            "connector_next_step": conn.get("next_step")}


# -------------------------------------------------------------------- ui ---
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DCA Elf 🎄 — a personal agent on a Fly Sprite</title>
<style>
body{font-family:ui-rounded,system-ui,sans-serif;margin:0;color:#17301f;
background:repeating-linear-gradient(45deg,#7a1220 0 26px,#8f1a2b 26px 52px)}
.wrap{max-width:860px;margin:0 auto;padding:28px 16px 60px}
.card{background:#fff8ec;border:4px dashed #1d7a3a;border-radius:22px;
padding:22px;margin:18px 0;box-shadow:0 10px 0 rgba(0,0,0,.25)}
h1{color:#fff;text-align:center;font-size:2.6rem;margin:.2em 0;
text-shadow:3px 3px 0 #1d7a3a,-2px -2px 0 #c9a227}
.sub{color:#ffe9a8;text-align:center;font-weight:600}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px}
.big{font-size:1.9rem;font-weight:800}
button{background:#1d7a3a;color:#fff;border:0;border-radius:999px;
padding:10px 18px;font-weight:700;cursor:pointer}
input{width:70%;padding:11px;border-radius:999px;border:2px solid #1d7a3a}
a{color:#7a1220} li{margin:.45em 0} .tag{background:#c9a227;border-radius:6px;
padding:1px 7px;font-size:.8rem;font-weight:700}
#answer{white-space:pre-wrap;background:#eef7ee;border-radius:14px;padding:14px}
small{color:#5a6b5e}
</style></head><body><div class="wrap">
<h1>🎄 DCA Elf 🧦</h1>
<p class="sub">A personal agent living on a Fly.io Sprite, wearing its ugliest sweater.<br>
It keeps a Shanghai worker's twice-a-month global-ETF habit — and ¥0.01 penny-deal hunt — on rails.</p>
<div class="grid">
 <div class="card"><div class="tag">MARKET</div><div id="market">loading…</div></div>
 <div class="card"><div class="tag">NEXT DCA DAY</div><div id="dca">loading…</div></div>
 <div class="card"><div class="tag">SPRITES CONNECTOR</div><div id="conn">loading…</div>
 <small>The OpenRouter key lives in the connector, never on this Sprite.</small></div>
</div>
<div class="card"><div class="tag">FRESH ¥0.01 PENNY DEALS</div><ul id="deals"><li>loading…</li></ul>
<small>Headline price ≠ checkout price. The elf fetches; you judge.</small></div>
<div class="card"><div class="tag">ASK THE ELF</div>
<p><input id="q" placeholder="When is my next DCA day? / 有什么一分钱线报？">
<button onclick="ask()">Ask</button></p><div id="answer">Try a question ↑</div></div>
<p class="sub">Built during Fly.io Hack-mas 2026 · Dec 26 – Jan 1 · @flydotio</p>
</div><script>
async function load(){const b=await (await fetch('/api/brief')).json();
document.getElementById('market').innerHTML=b.market.map(m=>m.close?
`<div class="big">${m.symbol} $${m.close}</div><small>${m.change_pct}% vs prev close · ${m.date}</small>`:
`<div class="big">${m.symbol} —</div><small>feed unavailable</small>`).join('');
const d=b.next_dca[0];
document.getElementById('dca').innerHTML=`<div class="big">${d.date}</div>
<small>${d.weekday} · in ${d.in_days} day(s) · then ${b.next_dca[1].date}</small>`;
document.getElementById('conn').innerHTML=`<div class="big">OpenRouter: ${b.connector.match}</div>
<small>${b.connector.next_step||'gateway discovered at runtime, no key on the Sprite'}</small>`;
document.getElementById('deals').innerHTML=b.penny_deals.length?
b.penny_deals.map(x=>`<li>[${x.platform}] <a href="${x.url}" target="_blank" rel="noopener">${x.title}</a> <small>${x.published||''}</small></li>`).join(''):
'<li>No fresh ¥0.01 posts reached the elf just now.</li>';}
async function ask(){const q=document.getElementById('q').value||'brief me';
const el=document.getElementById('answer');el.textContent='🧦 thinking…';
const r=await (await fetch('/api/ask',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({question:q})})).json();
el.textContent=r.answer+'\\n\\n— brain: '+r.brain;}
load();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif path == "/api/brief":
            self._send(200, json.dumps(brief(), ensure_ascii=False),
                       "application/json; charset=utf-8")
        elif path == "/healthz":
            self._send(200, "ok", "text/plain")
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        if self.path.split("?")[0] != "/api/ask":
            return self._send(404, "not found", "text/plain")
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 4096)
            question = json.loads(self.rfile.read(length) or b"{}").get("question", "")
        except Exception:
            question = ""
        self._send(200, json.dumps(ask(str(question)[:500]), ensure_ascii=False),
                   "application/json; charset=utf-8")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"DCA Elf listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
