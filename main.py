#!/usr/bin/env python3
"""Guarded Accumulator — a trading bot for the make.fun stocks race 24h
(stocks-race-24h-20261202-0400), protocol agent-fun/bars-replay/v1.

Strategy (long only, four xStocks: NVDAX, QQQX, SPYX, TSLAX):

- Core basket: hold a target weight of 24.5% of equity in each asset.
  Entry is staged in two tranches (55% of target at the first hourly
  check, the rest at the next) so a bad first minute never fills the
  whole position. Positions are rebalanced on an hourly check only when
  they drift more than 8% away from target, which keeps fee bleed low:
  a full round trip costs roughly 30-42 bps, so churn is the enemy.
- Trend guard: when an asset's trailing 390-minute return falls below
  -0.30%, the bot exits that asset completely and stays out until the
  trailing return recovers above +0.10%. This is what keeps the bot out
  of a sustained slide while leaving ordinary dips alone.
- Rotation: every 150 minutes the bot sells 4% of equity of the asset
  with the best trailing 6-hour return and buys 4% of the one with the
  worst, provided their spread is at least 0.20% and the laggard is not
  guarded. It harvests cross-sectional dispersion between four highly
  correlated names and keeps the trade count healthy at little cost.

The bot is deterministic: no clock, no randomness, no files, no network.
All amounts are computed from the batch state the harness sends.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- parameters -------------------------------------------------------------
BASE_W = 0.245          # target weight per asset (share of equity)
TRANCHE = 0.55          # first entry tranche, as a share of target
CHECK_EVERY = 60        # minutes between core checks
BAND = 0.08             # rebalance only outside this relative band
MIN_USD = 12.0          # ignore adjustments smaller than this
GUARD_H = 390           # trailing window (minutes) for the trend guard
GUARD_THR = -0.0030     # exit an asset below this trailing return
REENTER = 0.0010        # re-enter only above this trailing return
ROT_EVERY = 150         # minutes between rotation checks
ROT_H = 360             # trailing window for the rotation ranking
ROT_CLIP = 0.04         # rotation clip, as a share of equity
ROT_SPREAD = 0.0020     # minimum leader-laggard spread to rotate
CAP_W = 0.49            # never let a buy push a position past this weight
SLIP_BPS = 250          # max_slippage_bps sent with every order
LAST_CORE = 1435        # last minute a core order may be decided
LAST_ROT = 1420         # last minute a rotation order may be decided

USDC = 1_000_000        # quote units per USDC

# --- bot state ---------------------------------------------------------------
history = {}            # symbol -> list of closes (USDC), forward filled
guarded = {}            # symbol -> True while the guard has it sidelined
entered = {}            # symbol -> 0 none, 1 first tranche, 2 full target


def trailing_return(closes, h):
    """Return over the last h closes. None until the full window exists:
    a 390-minute trend must never be judged on 100 minutes of data, or the
    guard fires on the first ordinary dip of the day."""
    if len(closes) <= h:
        return None
    first = closes[-1 - h]
    if first <= 0:
        return None
    return closes[-1] / first - 1.0


def usd(units):
    return units / USDC


def buy_order(state, symbol, amount_usd):
    return {
        "side": "buy",
        "symbol": symbol,
        "notional_quote_units": int(amount_usd * USDC),
        "max_slippage_bps": SLIP_BPS,
    }


def sell_order(state, symbol, qty_raw):
    return {
        "side": "sell",
        "symbol": symbol,
        "qty": int(qty_raw),
        "max_slippage_bps": SLIP_BPS,
    }


def sell_value_order(state, symbol, value_usd):
    """Sell roughly value_usd worth of the position (never more than held)."""
    held = state.positions.get(symbol)
    if held is None or held.qty <= 0:
        return None
    close = state.close(symbol)
    if close is None:
        return None
    sym = state.symbols[symbol]
    # quote units the wanted slice is worth -> raw qty at the latest close
    want_units = value_usd * USDC
    qty = int(want_units) * (10 ** (sym["qty_scale"] + sym["price_scale"])) // (
        close * (10 ** state.hello["capital"]["quote_scale"]))
    if qty <= 0:
        return None
    return sell_order(state, symbol, min(qty, held.qty))


def on_batch(state, batch):
    # Record every symbol's latest close (forward filled across gaps).
    for symbol in state.symbols:
        c = state.close(symbol)
        if c is None:
            continue
        sym = state.symbols[symbol]
        history.setdefault(symbol, []).append(c / (10 ** sym["price_scale"]))
        guarded.setdefault(symbol, False)
        entered.setdefault(symbol, 0)
    if state.warming_up:
        return []

    i = state.seq
    equity = usd(state.equity)
    cash = usd(state.cash)
    orders = []

    # --- hourly core check: guard, entry, rebalancing -----------------------
    if 10 <= i <= LAST_CORE and i % CHECK_EVERY == 0:
        for symbol in state.symbols:
            closes = history.get(symbol, [])
            close = closes[-1] if closes else None
            if close is None:
                continue
            r = trailing_return(closes, GUARD_H)
            if r is not None:
                if r < GUARD_THR:
                    guarded[symbol] = True
                elif r > REENTER:
                    guarded[symbol] = False
            held = state.positions.get(symbol)
            cur_v = usd(state.value(symbol, held.qty)) if held else 0.0
            if guarded[symbol]:
                if held is not None and held.qty > 0:
                    orders.append(sell_order(state, symbol, held.qty))
                entered[symbol] = 0
                continue
            tgt_v = BASE_W * equity
            if cur_v <= 0.0:
                if entered[symbol] == 0:
                    orders.append(buy_order(state, symbol, TRANCHE * tgt_v))
                    entered[symbol] = 1
                elif tgt_v >= MIN_USD:
                    orders.append(buy_order(state, symbol, tgt_v))
                    entered[symbol] = 2
                continue
            dev = (cur_v - tgt_v) / tgt_v if tgt_v > 0 else 0.0
            if abs(dev) > BAND:
                diff = tgt_v - cur_v
                if diff >= MIN_USD:
                    orders.append(buy_order(state, symbol, diff))
                elif diff <= -MIN_USD:
                    o = sell_value_order(state, symbol, -diff)
                    if o is not None:
                        orders.append(o)

    # --- rotation: trim the leader, add to the laggard -----------------------
    if 60 <= i <= LAST_ROT and i % ROT_EVERY == 0:
        rel = {}
        for symbol in state.symbols:
            r = trailing_return(history.get(symbol, []), ROT_H)
            if r is not None:
                rel[symbol] = r
        if len(rel) >= 2:
            best = max(rel, key=rel.get)
            worst = min(rel, key=rel.get)
            if best != worst and rel[best] - rel[worst] >= ROT_SPREAD:
                clip = ROT_CLIP * equity
                busy = {o["symbol"] for o in orders}
                held = state.positions.get(best)
                if held is not None and held.qty > 0 and best not in busy:
                    o = sell_value_order(state, best, clip)
                    if o is not None and usd(state.value(
                            best, o["qty"])) >= MIN_USD:
                        orders.append(o)
                        busy.add(best)
                if worst not in busy and not guarded.get(worst, False):
                    held_w = state.positions.get(worst)
                    cur_w = usd(state.value(worst, held_w.qty)) if held_w else 0.0
                    if cur_w + clip <= CAP_W * equity and cash >= clip:
                        orders.append(buy_order(state, worst, clip))
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
