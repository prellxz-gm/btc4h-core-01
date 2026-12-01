"""Variant B (G-core): full-size core-long build, minimal churn to the guardrail.

Buys $1000 of CBBTC in ten $100 slices starting at bar 2, then fires
$105-sell / $100-buy churn pairs every 20 bars until 24 filled trades.
No signals, no stops, no exits except the forced end-of-window flatten.
Deterministic, standard library only, no clock, no network, no random.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
CORE_TARGET = 1000000000        # $1000 in quote units (scale 6)
SLICE = 100000000               # $100 buy slice
CHURN_SELL_VALUE = 105000000    # $105 sell leg
CHURN_BUY = 100000000           # $100 buy leg
TRADE_TARGET = 24               # filled trades incl. the 10 core buys
CHURN_START_SEQ = 30
CHURN_PERIOD = 20
MAX_SLIPPAGE_BPS = 300

# Run state, one process = one run, so plain module globals are enough.
_core_spent = 0        # filled notional of build buys (client ids starting with "b")
_filled_trades = 0     # every own filled order seen in batch fills
_build_n = 0           # build buys sent so far (fresh id per attempt)
_sell_n = 0            # churn sells sent so far
_buy_n = 0             # churn buys sent so far
_pair_open = False     # a churn sell is out, its buy leg is due next bar
_sell_filled = False   # the open pair's sell actually filled (seen in fills)
_next_pair_seq = CHURN_START_SEQ


def _qty_for_value(close, value_units):
    """Qty of CBBTC worth `value_units` quote units at `close`, truncated.

    value = qty * close * 10**quote_scale / 10**(qty_scale + price_scale),
    with quote_scale 6, qty_scale 8, price_scale 5, so
    qty = value * 10**13 // (close * 10**6).
    """
    return value_units * 10 ** 13 // (close * 10 ** 6)


def on_batch(state, batch):
    global _core_spent, _filled_trades, _build_n, _sell_n, _buy_n
    global _pair_open, _sell_filled, _next_pair_seq

    # Fold this batch's fills in first: they report last bar's orders.
    # Only FILLED orders count, never sent or rejected ones.
    for fill in batch.get("fills", []):
        if fill.get("status") != "filled":
            continue
        _filled_trades += 1
        if fill.get("client_id", "").startswith("cs"):
            _sell_filled = True
        if fill.get("client_id", "").startswith("b"):
            _core_spent += int(fill["notional_quote_units"])

    close = state.close(SYMBOL)
    if close is None:
        return []
    seq = state.seq

    # Core build: one $100 buy per batch from seq 2 until $1000 is filled.
    # A rejected buy simply retries on the next bar (fresh client id).
    if _core_spent < CORE_TARGET and seq >= 2 and state.cash >= SLICE:
        _build_n += 1
        return [{
            "side": "buy",
            "client_id": "b%d" % _build_n,
            "symbol": SYMBOL,
            "notional_quote_units": SLICE,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }]

    # Churn: after the core is built, one pair per period until the target.
    if _core_spent >= CORE_TARGET and _filled_trades < TRADE_TARGET:
        holding = state.positions.get(SYMBOL)
        held_qty = holding.qty if holding is not None else 0
        if not _pair_open:
            if seq >= _next_pair_seq:
                qty = _qty_for_value(close, CHURN_SELL_VALUE)
                if 0 < qty <= held_qty and state.value(SYMBOL, qty) >= SLICE:
                    _sell_n += 1
                    _pair_open = True
                    _sell_filled = False
                    _next_pair_seq = seq + CHURN_PERIOD
                    return [{
                        "side": "sell",
                        "client_id": "cs%d" % _sell_n,
                        "symbol": SYMBOL,
                        "qty": qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }]
        else:
            # Buy leg, due on the bar after the sell, and only if that
            # sell actually filled. If it was rejected the pair just ends
            # with no buy sent (cash would be short anyway).
            _pair_open = False
            if _sell_filled and state.cash >= CHURN_BUY:
                _buy_n += 1
                return [{
                    "side": "buy",
                    "client_id": "cb%d" % _buy_n,
                    "symbol": SYMBOL,
                    "notional_quote_units": CHURN_BUY,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]

    return []


makefun_bars.run(on_batch)
