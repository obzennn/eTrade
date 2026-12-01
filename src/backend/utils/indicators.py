from typing import Dict, List


def calculate_ema(values: List[float], period: int) -> float:
    """Computes Exponential Moving Average over a price sequence."""
    if not values:
        return 0.0
    k = 2.0 / (period + 1)
    ema = float(values[0])
    for v in values[1:]:
        ema = (float(v) * k) + (ema * (1.0 - k))
    return ema


def calculate_rsi(values: List[float], period: int = 14) -> float:
    """Computes RSI(14) with flat/synthetic data protection (returns 50.0 when <5 non-zero deltas)."""
    if len(values) < period + 1:
        return 50.0
    gains: List[float] = []
    losses: List[float] = []
    non_zero_deltas = 0
    for i in range(1, len(values)):
        diff = float(values[i]) - float(values[i - 1])
        if abs(diff) > 1e-12:
            non_zero_deltas += 1
        if diff >= 0:
            gains.append(diff)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(abs(diff))

    if non_zero_deltas < 5:
        return 50.0

    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_gain == 0.0 and avg_loss == 0.0:
        return 50.0
    if avg_loss == 0.0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def calculate_atr(
    highs: List[float],
    lows: List[float],
    closes: List[float],
    period: int = 14,
    fallback_default: float = 10.0,
) -> float:
    """Computes Average True Range over recent candles."""
    if len(closes) < 2:
        return (float(closes[-1]) * 0.01) if closes else fallback_default
    trs: List[float] = []
    for i in range(1, len(closes)):
        h = float(highs[i])
        l = float(lows[i])
        cp = float(closes[i - 1])
        trs.append(max(h - l, abs(h - cp), abs(l - cp)))
    return sum(trs[-period:]) / min(len(trs), period)


def detect_fvg_directional(highs: List[float], lows: List[float]) -> Dict[str, bool]:
    """Detects directional Fair Value Gaps in the last 5 candles."""
    if len(highs) < 5 or len(lows) < 5:
        return {"bullish_fvg": False, "bearish_fvg": False, "fvg_detected": False}
    bullish = False
    bearish = False
    start_idx = max(2, len(highs) - 5)
    for i in range(start_idx, len(highs)):
        if float(lows[i]) > float(highs[i - 2]):
            bullish = True
        if float(highs[i]) < float(lows[i - 2]):
            bearish = True
    return {
        "bullish_fvg": bullish,
        "bearish_fvg": bearish,
        "fvg_detected": bullish or bearish,
    }


def detect_order_block_directional(
    closes: List[float],
    highs: List[float],
    lows: List[float],
    volumes: List[float],
    vol_mult: float = 1.35,
) -> Dict[str, bool]:
    """Detects directional institutional Order Block interaction using standardized 1.35x volume spike."""
    if len(closes) < 10 or len(volumes) < 10:
        return {"bullish_ob": False, "bearish_ob": False, "order_block_detected": False}
    avg_vol = sum(volumes[-10:]) / 10.0
    cur_price = float(closes[-1])
    bullish_ob = False
    bearish_ob = False
    for i in range(len(closes) - 8, len(closes) - 2):
        if float(volumes[i]) > avg_vol * vol_mult:
            hi = float(highs[i])
            lo = float(lows[i])
            if lo <= cur_price <= hi:
                mid_p = (hi + lo) / 2.0
                prev_c = float(closes[i - 1]) if i > 0 else mid_p
                if float(closes[i]) >= prev_c or cur_price >= mid_p:
                    bullish_ob = True
                if float(closes[i]) <= prev_c or cur_price < mid_p:
                    bearish_ob = True
    return {
        "bullish_ob": bullish_ob,
        "bearish_ob": bearish_ob,
        "order_block_detected": bullish_ob or bearish_ob,
    }
