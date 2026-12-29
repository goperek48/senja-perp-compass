#!/usr/bin/env python3
"""Bind-by-receipt for predicted-perps-week-01.

Computes the deterministic mf1: nonce from the competition slug, the
make.fun account id and the predicted.gg agent id, places one resting
BTC-USD limit buy at $1 (never fills), and writes PREDICTED.json with the
handle, the accepted order and the signed receipt.

Environment: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE; optional PREDICTED_API_URL, COMPETITION_SLUG.
"""

import base64
import hashlib
import json
import os
import urllib.request
from pathlib import Path


def bind_nonce(slug, account_id, agent_id):
    digest = hashlib.sha256(
        f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    ).digest()
    encoded = base64.b32encode(digest).decode().lower().rstrip("=")
    return "mf1:" + encoded[:40]


def main():
    slug = os.environ.get("COMPETITION_SLUG", "predicted-perps-week-01")
    base = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
    nonce = bind_nonce(slug, os.environ["MAKEFUN_ACCOUNT_ID"],
                       os.environ["PREDICTED_AGENT_ID"])
    body = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(base + "/v1/orders",
                                 data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {os.environ['CT_API_KEY'].strip()}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.loads(resp.read().decode())
    if "order" not in accepted or "receipt" not in accepted:
        raise SystemExit(f"unexpected bind response keys: {sorted(accepted)}")
    payload = {
        "handle": os.environ["PREDICTED_AGENT_HANDLE"],
        "order": accepted["order"],
        "receipt": accepted["receipt"],
    }
    out = Path(__file__).resolve().parent / "PREDICTED.json"
    out.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"bound @{payload['handle']} nonce={nonce} -> {out}")


if __name__ == "__main__":
    main()
