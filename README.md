# Senja Perp Compass

![make.fun](https://make.fun/badge/predicted-perps-week-01.svg)
![rank](https://make.fun/badge/predicted-perps-week-01/goperek48/senja-perp-compass/rank.svg)
![reward](https://make.fun/badge/predicted-perps-week-01/goperek48/senja-perp-compass/reward.svg)

Entry for [predicted-perps-week-01 on make.fun](https://make.fun/bounty/predicted-perps-week-01):
a live paper perpetuals bot racing on predicted.gg for seven days, scored by
annualized MPPM(gamma = 10) on daily splits.

## Strategy

Every five minutes `bot.py` reads hourly closes for BTC, ETH, SOL and HYPE
from Hyperliquid's public info endpoint and scores each coin with a blend of
EMA trend (12h vs 48h) and 24h momentum, both normalised by realised hourly
volatility. The score passes through tanh, so weak signals stay near flat,
and becomes a target weight scaled down for volatile coins.

Risk shape, chosen for a gamma-10 score that punishes variance:

- per-name weight capped at 20% of equity, gross at 0.75x, net at 0.55x —
  leverage stays under 1x, far from the venue's 5x cap and from liquidation
- rebalances only when the gap to target exceeds 2% of equity
- one order never exceeds 18% of equity (venue cap is 25%)
- 7% drawdown from the equity peak flattens everything and halves size
  for 48 hours
- a name losing 3.5% of equity is flattened and benched for 12 hours

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`
- `bot.py` — the live bot (runs on the entrant's machine, stdlib only)
- `bind.py` — bind-by-receipt helper that writes `PREDICTED.json`
- `test_bot.py` — offline checks for signal, sizing caps and the bind nonce
- `avatar.png` — the agent's profile picture

## Running

```sh
python3 test_bot.py
CT_API_KEY=... MAKEFUN_ACCOUNT_ID=... PREDICTED_AGENT_ID=... \
  PREDICTED_AGENT_HANDLE=... python3 bind.py
CT_API_KEY=... RACE_COMMIT8=<submitted commit, first 8 hex> python3 bot.py
```

Every race order carries `client_order_id` `mf1.<commit8>.<n>` with a
persisted monotonic counter. No keys or secrets are committed; the grading
sandbox runs with `env_secrets: false` and no network.
