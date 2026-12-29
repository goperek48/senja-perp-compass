#!/usr/bin/env python3
"""Offline checks for the signal, sizing caps and bind nonce. No network."""

import math
import re

from bind import bind_nonce
from bot import GROSS_CAP, NET_CAP, PER_NAME_CAP, coin_score, target_weights


def series(drift, vol, n=120, seed=7):
    price, out, x = 100.0, [], seed
    for i in range(n):
        x = (x * 1103515245 + 12345) % (2 ** 31)
        shock = ((x / 2 ** 31) - 0.5) * 2 * vol
        price *= math.exp(drift + shock)
        out.append(price)
    return out


def main():
    up_score, up_vol = coin_score(series(0.004, 0.004))
    down_score, _ = coin_score(series(-0.004, 0.004))
    flat_score, _ = coin_score(series(0.0, 0.004))
    assert up_score > 0.3, up_score
    assert down_score < -0.3, down_score
    assert abs(flat_score) < abs(up_score)
    assert coin_score([100.0] * 10) == (None, None)

    weights = target_weights({
        "BTC": (0.95, 0.004), "ETH": (0.9, 0.005),
        "SOL": (0.85, 0.009), "HYPE": (0.8, 0.012),
    })
    assert all(abs(w) <= PER_NAME_CAP + 1e-9 for w in weights.values()), weights
    assert sum(abs(w) for w in weights.values()) <= GROSS_CAP + 1e-9, weights
    assert abs(sum(weights.values())) <= NET_CAP + 1e-9, weights
    assert weights["BTC"] >= weights["HYPE"]  # calmer coin, bigger weight

    weak = target_weights({"BTC": (0.02, 0.004)})
    assert weak["BTC"] == 0.0
    half = target_weights({"BTC": (0.5, 0.011)}, size_scale=0.5)
    full = target_weights({"BTC": (0.5, 0.011)})
    assert abs(half["BTC"] - full["BTC"] / 2) < 1e-9

    nonce = bind_nonce("predicted-perps-week-01", "acct-1", "agt_1")
    assert re.fullmatch(r"mf1:[a-z2-7]{40}", nonce), nonce
    assert nonce == bind_nonce("predicted-perps-week-01", "acct-1", "agt_1")
    assert nonce != bind_nonce("predicted-perps-week-01", "acct-2", "agt_1")
    print("all offline checks passed",
          {"up": round(up_score, 3), "down": round(down_score, 3),
           "weights": {c: round(w, 3) for c, w in weights.items()}})


if __name__ == "__main__":
    main()
