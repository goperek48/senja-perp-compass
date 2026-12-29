#!/usr/bin/env python3
"""Senja Perp Compass: live paper perpetuals bot for predicted-perps-week-01.

Strategy, in one paragraph: every five minutes the bot reads hourly closes
for BTC, ETH, SOL and HYPE from Hyperliquid's public info endpoint, scores
each coin with a blend of EMA trend (12h vs 48h) and 24h momentum, both
normalised by realised hourly volatility, and turns that score into a target
weight through tanh so weak signals stay near flat. Weights are scaled down
for volatile coins, capped per name, capped in gross and in net, and only
traded when the gap to target is worth paying spread for. A 7% drawdown
from the equity peak flattens everything and halves size for two days; a
single name losing 3.5% of equity is flattened and benched for 12 hours.
Gross exposure never exceeds 0.75x equity, so leverage stays under 1x and
liquidation is not a realistic outcome.

Scoring is MPPM(gamma=10) on daily splits, which punishes variance hard:
the design goal is a small, steady drift, not a lottery ticket.

Environment:
  CT_API_KEY        predicted.gg agent key (required, never committed)
  RACE_COMMIT8      first 8 hex chars of the submitted commit (required)
  PREDICTED_API_URL API base, default https://api.predicted.gg
  STATE_FILE        JSON state path, default ./bot-state.json
  POLL_SEC          cycle seconds, default 300

Usage: python3 bot.py [--once] [--dry-run]
"""

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

COINS = ["BTC", "ETH", "SOL", "HYPE"]
HL_INFO = "https://api.hyperliquid.xyz/info"
PER_NAME_CAP = 0.20
GROSS_CAP = 0.75
NET_CAP = 0.55
DEADBAND = 0.02           # ignore target gaps under 2% of equity
MIN_SCORE = 0.035         # below this the target is flat
FULL_SCORE = 0.45         # score at which a name reaches its cap
MAX_ORDER_FRAC = 0.18     # venue caps one order at 25% of equity; stay under
DD_FLATTEN = 0.07
NAME_STOP_FRAC = 0.035
NAME_COOLDOWN_SEC = 12 * 3600
HALF_SIZE_SEC = 48 * 3600


def log(event, **fields):
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": event}
    row.update(fields)
    print(json.dumps(row), flush=True)


def http_json(url, payload=None, headers=None, timeout=20):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "senja-perp-compass/1.0")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


class Venue:
    def __init__(self, base, key):
        self.base = base.rstrip("/")
        self.headers = {"Authorization": f"Bearer {key}"}

    def get(self, path):
        return http_json(self.base + path, headers=self.headers)

    def order(self, body):
        return http_json(self.base + "/v1/orders", payload=body, headers=self.headers)

    def qty_increment(self, symbol):
        info = self.get(f"/v1/instruments/{symbol}")
        return float(info.get("qty_increment") or 0.0001)


def hourly_closes(coin, hours=120):
    end = int(time.time() * 1000)
    start = end - hours * 3600 * 1000
    candles = http_json(HL_INFO, {
        "type": "candleSnapshot",
        "req": {"coin": coin, "interval": "1h", "startTime": start, "endTime": end},
    })
    return [float(c["c"]) for c in candles if float(c["c"]) > 0]


def ema(values, span):
    k = 2.0 / (span + 1.0)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1.0 - k)
    return out


def realised_vol(closes):
    rets = [math.log(b / a) for a, b in zip(closes[-49:], closes[-48:])]
    if len(rets) < 12:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(math.sqrt(var), 1e-4)


def coin_score(closes):
    """Trend+momentum z-blend squashed to (-1, 1); None if data is thin."""
    if len(closes) < 56:
        return None, None
    vol = realised_vol(closes)
    if vol is None:
        return None, None
    last = closes[-1]
    trend_z = math.log(ema(closes, 12) / ema(closes, 48)) / (vol * math.sqrt(12))
    mom_z = math.log(last / closes[-25]) / (vol * math.sqrt(24))
    raw = 0.55 * trend_z + 0.45 * mom_z
    return math.tanh(0.6 * raw), vol


def target_weights(scores_vols, size_scale=1.0):
    weights = {}
    for coin, (score, vol) in scores_vols.items():
        if score is None or abs(score) < MIN_SCORE:
            weights[coin] = 0.0
            continue
        vol_scale = min(1.15, max(0.35, 0.011 / vol))
        strength = max(-1.0, min(1.0, score / FULL_SCORE))
        w = strength * PER_NAME_CAP * vol_scale * size_scale
        weights[coin] = max(-PER_NAME_CAP, min(PER_NAME_CAP, w))
    gross = sum(abs(w) for w in weights.values())
    if gross > GROSS_CAP:
        weights = {c: w * GROSS_CAP / gross for c, w in weights.items()}
    net = sum(weights.values())
    if abs(net) > NET_CAP:
        excess = (abs(net) - NET_CAP) / len(weights)
        sign = 1.0 if net > 0 else -1.0
        weights = {c: w - sign * excess for c, w in weights.items()}
    return weights


class Bot:
    def __init__(self, dry_run=False):
        self.dry_run = dry_run
        self.commit8 = os.environ["RACE_COMMIT8"].strip().lower()
        if len(self.commit8) != 8 or any(c not in "0123456789abcdef" for c in self.commit8):
            raise SystemExit("RACE_COMMIT8 must be 8 hex characters")
        self.venue = Venue(
            os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg"),
            os.environ["CT_API_KEY"].strip(),
        )
        self.increments = {}
        self.state_path = Path(os.environ.get("STATE_FILE", "bot-state.json"))
        self.state = self._load_state()

    def _load_state(self):
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text())
            except (ValueError, OSError):
                pass
        return {"seq": int(time.time()), "peak_equity": 0.0,
                "half_until": 0, "cooldowns": {}}

    def _save_state(self):
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state))
        tmp.replace(self.state_path)

    def next_tag(self):
        self.state["seq"] += 1
        return f"mf1.{self.commit8}.{self.state['seq']}"

    def send(self, coin, delta_usd, price, equity):
        """Market order(s) moving `coin` by delta_usd, chunked under the cap."""
        remaining = delta_usd
        while abs(remaining) > equity * 0.004:
            chunk = max(-equity * MAX_ORDER_FRAC,
                        min(equity * MAX_ORDER_FRAC, remaining))
            # floor qty to the venue increment (0.0001 ETH, 0.01 SOL/HYPE)
            symbol = f"{coin}-PERP.HYPERLIQUID"
            if symbol not in self.increments:
                self.increments[symbol] = self.venue.qty_increment(symbol)
            inc = self.increments[symbol]
            qty = math.floor(abs(chunk) / price / inc) * inc
            if qty <= 0:
                break
            qty_text = f"{qty:.8f}".rstrip("0").rstrip(".")
            body = {
                "client_order_id": self.next_tag(),
                "symbol": f"{coin}-PERP.HYPERLIQUID",
                "asset_class": "crypto",
                "side": "buy" if chunk > 0 else "sell",
                "type": "market",
                "qty": qty_text,
                "time_in_force": "gtc",
            }
            if self.dry_run:
                log("dry_order", **body)
            else:
                accepted = self.venue.order(body)
                order = accepted.get("order", {})
                log("order", coin=coin, side=body["side"], qty=body["qty"],
                    tag=body["client_order_id"], status=order.get("status"))
            remaining -= chunk
        self._save_state()

    def cycle(self):
        account = self.venue.get("/v1/account")
        equity = float(account["equity"])
        if equity <= 0:
            log("bad_equity", equity=equity)
            return
        positions = {}
        for p in self.venue.get("/v1/positions").get("items", []):
            positions[p["symbol"]] = p

        peak = max(self.state.get("peak_equity", 0.0), equity)
        self.state["peak_equity"] = peak
        drawdown = 1.0 - equity / peak if peak > 0 else 0.0
        now = time.time()
        if drawdown >= DD_FLATTEN and now >= self.state.get("half_until", 0):
            log("dd_flatten", equity=equity, peak=peak, drawdown=round(drawdown, 4))
            self.state["half_until"] = now + HALF_SIZE_SEC
            self.state["peak_equity"] = equity
            for coin in COINS:
                pos = positions.get(f"{coin}-PERP.HYPERLIQUID")
                if pos and float(pos["qty"]) != 0:
                    price = float(pos.get("mark_price") or pos["avg_cost"])
                    self.send(coin, -float(pos["qty"]) * price, price, equity)
            self._save_state()
            return

        size_scale = 0.5 if now < self.state.get("half_until", 0) else 1.0
        scores, prices = {}, {}
        for coin in COINS:
            closes = None
            for attempt in range(2):
                try:
                    closes = hourly_closes(coin)
                    break
                except Exception as exc:  # price source hiccup / 429: retry once
                    if attempt == 1:
                        log("price_error", coin=coin, error=str(exc)[:160])
                    time.sleep(3)
            if not closes:
                scores[coin] = (None, None)
                continue
            prices[coin] = closes[-1]
            scores[coin] = coin_score(closes)
            time.sleep(1)

        weights = target_weights(scores, size_scale)
        cooldowns = self.state.setdefault("cooldowns", {})
        for coin in COINS:
            pos = positions.get(f"{coin}-PERP.HYPERLIQUID")
            qty = float(pos["qty"]) if pos else 0.0
            price = prices.get(coin) or (float(pos["mark_price"]) if pos and pos.get("mark_price") else None)
            if not price:
                continue
            current_usd = qty * price
            unreal = float(pos.get("unrealized_pnl") or 0.0) if pos else 0.0
            if qty != 0 and unreal < -NAME_STOP_FRAC * equity:
                log("name_stop", coin=coin, unreal=unreal, equity=equity)
                cooldowns[coin] = now + NAME_COOLDOWN_SEC
                self.send(coin, -current_usd, price, equity)
                continue
            target_usd = weights[coin] * equity
            if now < cooldowns.get(coin, 0):
                target_usd = 0.0
            delta = target_usd - current_usd
            if abs(delta) < DEADBAND * equity:
                continue
            log("rebalance", coin=coin, score=round(scores[coin][0] or 0, 3),
                weight=round(weights[coin], 4), current=round(current_usd, 2),
                target=round(target_usd, 2), equity=round(equity, 2))
            try:
                self.send(coin, delta, price, equity)
            except Exception as exc:
                log("order_error", coin=coin, error=str(exc)[:200])
        self._save_state()
        log("cycle_done", equity=round(equity, 2), drawdown=round(drawdown, 4),
            weights={c: round(w, 4) for c, w in weights.items()})

    def run(self):
        poll = int(os.environ.get("POLL_SEC", "300"))
        log("start", commit8=self.commit8, coins=COINS, poll=poll, dry=self.dry_run)
        while True:
            try:
                self.cycle()
            except Exception as exc:
                log("cycle_error", error=str(exc)[:240])
            time.sleep(poll)


if __name__ == "__main__":
    bot = Bot(dry_run="--dry-run" in sys.argv)
    if "--once" in sys.argv:
        bot.cycle()
    else:
        bot.run()
