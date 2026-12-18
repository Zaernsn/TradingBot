"""Weekly momentum rotation on completed daily candles.

Researched 18 Dec 2026 on 2020-2026 hourly data (see research/momentum_rotation):
hold the three strongest coins by 14-day return, equally weighted, only while
BTC closes above its 100-day mean. Capital is split into seven tranches; each
completed day one tranche adopts that day's selection, so every tranche
rebalances weekly and the result does not depend on a lucky weekday.
"""
from dataclasses import dataclass
from datetime import timedelta
import math

ROTATION_UNIVERSE = ('BTC/EUR', 'ETH/EUR', 'SOL/EUR', 'XRP/EUR', 'ADA/EUR',
                     'DOGE/EUR', 'SHIB/EUR', 'PEPE/EUR', 'LINK/EUR', 'AVAX/EUR')
REGIME_SYMBOL = 'BTC/EUR'


@dataclass(frozen=True)
class RotationParameters:
    lookback_days: int = 14
    top_k: int = 3
    regime_days: int = 100
    tranches: int = 7
    min_history_days: int = 30


def _closes(candles):
    """Map completed daily candle start (date) -> close, ignoring invalid prices."""
    out = {}
    for candle in candles or []:
        close = float(candle.close)
        if math.isfinite(close) and close > 0:
            out[candle.timestamp.date()] = close
    return out


def daily_selection(closes, day, params=RotationParameters()):
    """Weights chosen with data up to and including ``day``'s close."""
    btc = closes.get(REGIME_SYMBOL, {})
    window = [btc.get(day - timedelta(days=i)) for i in range(params.regime_days)]
    if any(value is None for value in window):
        return None  # Not enough regime history: unknown, not cash by choice.
    if btc[day] <= sum(window) / len(window):
        return {}
    returns = {}
    for symbol, series in closes.items():
        now = series.get(day)
        then = series.get(day - timedelta(days=params.lookback_days))
        listed = series.get(day - timedelta(days=params.min_history_days))
        if now is None or then is None or listed is None:
            continue
        change = now / then - 1
        if change > 0:
            returns[symbol] = change
    top = sorted(returns, key=returns.get, reverse=True)[:params.top_k]
    return {symbol: 1 / params.top_k for symbol in top}


def rotation_targets(candles_by_symbol, params=RotationParameters()):
    """Average of the last ``tranches`` daily selections.

    Returns (weights, info). Weights sum to at most 1; the rest is cash.
    Raises ValueError when the regime symbol lacks the required history.
    """
    closes = {symbol: _closes(candles) for symbol, candles in candles_by_symbol.items()}
    btc = closes.get(REGIME_SYMBOL)
    if not btc:
        raise ValueError('BTC/EUR daily history is required for the rotation regime filter')
    last_day = max(btc)
    weights, selections = {}, {}
    for offset in range(params.tranches):
        day = last_day - timedelta(days=offset)
        selection = daily_selection(closes, day, params)
        if selection is None:
            raise ValueError(f'Rotation needs {params.regime_days + params.tranches} days of BTC/EUR history')
        selections[day.isoformat()] = sorted(selection)
        for symbol, weight in selection.items():
            weights[symbol] = weights.get(symbol, 0.) + weight / params.tranches
    regime_on = bool(daily_selection(closes, last_day, params) is not None and
                     btc[last_day] > sum(btc[last_day - timedelta(days=i)] for i in range(params.regime_days)) / params.regime_days)
    return weights, {'day': last_day.isoformat(), 'regime_on': regime_on, 'selections': selections}
