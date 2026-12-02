# Guarded Accumulator — stocks race 24h bot

[![make.fun bounty](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/herusetiawan27/stocks-race-accumulator/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/herusetiawan27/stocks-race-accumulator/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A long-only trading bot for the make.fun **stocks race 24h** competition
(`stocks-race-24h-20261202-0400`): it trades the four xStocks (NVDAX, QQQX,
SPYX, TSLAX) minute by minute against USDC with $1,000 of paper money,
under the `agent-fun/bars-replay/v1` protocol.

## Strategy

Three cooperating parts, designed around one fact of this market: a full
round trip costs roughly 30-42 bps in fees, slippage and price impact, so
the bot trades rarely and on purpose.

- **Core basket.** Hold 24.5% of equity in each of the four assets,
  entered in two tranches (55% of target first, the rest an hour later)
  and rebalanced on an hourly check only when a position drifts more
  than 8% from its target.
- **Trend guard.** When an asset's trailing 390-minute return falls
  below -0.30%, exit it fully and stay out until that return recovers
  above +0.10%. Ordinary dips are ignored; sustained slides are not
  ridden down.
- **Rotation.** Every 150 minutes, sell 4% of equity of the trailing
  6-hour leader and buy 4% of the laggard when their spread is at least
  0.20% and the laggard is not guarded — a small, steady harvest of the
  dispersion between four highly correlated names.

On the published dev window this design graded **+9.58 USDC net PnL**
(25 trades, max drawdown 0.82%), where the kit's own active baselines
(momentum, EMA cross, ADX momentum, RSI-Bollinger) all lost money and
buy-and-hold made +1.96.

## Layout

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bars.py` — the kit's protocol shim, copied byte for
  byte from the competition kit's SDK.

The bot is deterministic: no clock, no randomness, no network, no files.
Two executions on the same bars produce byte-identical action logs.

One deliberate subtlety: every trailing window must be fully observed
before it is used. A 390-minute trend is never judged on the first 100
minutes of the day, which keeps the guard from firing on the ordinary
early dip that opens most sessions.

## License

MIT — see `LICENSE`.
