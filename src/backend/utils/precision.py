from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from typing import Any, Optional, Tuple


def step_to_precision(step: float) -> int:
    """Computes exact decimal places for a tickSize or stepSize float."""
    if step <= 0 or step >= 1.0:
        return 0
    s = f"{Decimal(str(step)):f}".rstrip("0")
    if "." in s:
        return len(s.split(".")[1])
    return 0


def fallback_price_decimals(price: float, min_decimals: int = 2) -> int:
    """Returns order/bracket fallback decimal precision based on price magnitude."""
    p = abs(float(price or 0.0))
    if p < 0.001:
        return 7
    if p < 0.01:
        return 6
    if p < 0.1:
        return 5
    if p < 1.0:
        return max(4, min_decimals)
    if p < 10.0:
        return max(3, min_decimals)
    return max(2, min_decimals)


def decimals_from_tick(
    tick_size: Optional[float],
    reference_price: float = 0.0,
    min_decimals: int = 2,
) -> Tuple[int, float]:
    """Resolves (decimal_places, tick_step) from exchange tick_size or price magnitude fallback."""
    if tick_size is not None:
        try:
            t_val = float(tick_size)
            if t_val > 0:
                return step_to_precision(t_val), t_val
        except (TypeError, ValueError):
            pass
    dec = fallback_price_decimals(reference_price, min_decimals=min_decimals)
    return dec, 10.0 ** -dec


def quantize_to_tick(
    price: float,
    tick_size: Optional[float],
    rounding: str = ROUND_HALF_UP,
    reference_price: Optional[float] = None,
    min_decimals: int = 2,
) -> float:
    """Quantizes price strictly to a multiple of exchange tick_size using Decimal arithmetic."""
    if price <= 0:
        return 0.0
    ref_p = reference_price if (reference_price is not None and reference_price > 0) else price
    dec, tick = decimals_from_tick(tick_size, reference_price=ref_p, min_decimals=min_decimals)
    d_price = Decimal(str(float(price)))
    d_tick = Decimal(str(tick))
    ratio = (d_price / d_tick).quantize(Decimal("1e-10"), rounding=ROUND_HALF_UP)
    quantized = ratio.to_integral_value(rounding=rounding) * d_tick
    return round(float(quantized), dec)


def quantize_qty_to_step(
    qty: float,
    step_size: float,
    rounding: str = ROUND_FLOOR,
    min_qty: float = 0.0,
    qty_precision: Optional[int] = None,
) -> float:
    """Quantizes order quantity strictly to a multiple of exchange step_size using Decimal arithmetic."""
    if qty <= 0:
        return 0.0
    if step_size <= 0:
        return round(float(qty), 8)
    prec = int(qty_precision) if (qty_precision is not None and int(qty_precision) >= 0) else step_to_precision(step_size)
    eff_q = max(float(qty), float(min_qty)) if (min_qty and min_qty > 0) else float(qty)
    d_qty = Decimal(str(eff_q))
    d_step = Decimal(str(float(step_size)))
    ratio = (d_qty / d_step).quantize(Decimal("1e-10"), rounding=ROUND_HALF_UP)
    quantized = ratio.to_integral_value(rounding=rounding) * d_step
    val = float(quantized)
    if min_qty and min_qty > 0 and val < min_qty:
        val = float(min_qty)
    return float(int(round(val))) if prec == 0 else round(val, prec)


def round_price_with_client(
    client: Any,
    symbol: str,
    price: float,
    fallback_min_decimals: int = 4,
) -> float:
    """Rounds price via client.round_price when available, falling back to magnitude decimals."""
    if hasattr(client, "round_price"):
        try:
            rp = client.round_price(symbol, price)
            if isinstance(rp, (int, float)) and not isinstance(rp, bool) and rp > 0:
                return float(rp)
        except Exception:
            pass
    p = float(price)
    return round(p, fallback_price_decimals(p, min_decimals=fallback_min_decimals))


def round_dynamic_value(
    client: Any,
    symbol: str,
    val: float,
    reference_price: Optional[float] = None,
    extra_decimals: int = 0,
) -> float:
    """Rounds indicator or price values dynamically using SymbolSpec tick_size or price magnitude (up to 8 decimals)."""
    v = float(val or 0.0)
    if v == 0.0:
        return 0.0

    spec = None
    if hasattr(client, "get_symbol_spec"):
        try:
            sp = client.get_symbol_spec(symbol)
            if hasattr(sp, "price_precision") and isinstance(sp.price_precision, int):
                spec = sp
        except Exception:
            spec = None
    elif hasattr(client, "symbol_specs") and isinstance(getattr(client, "symbol_specs", None), dict):
        sp = client.symbol_specs.get((symbol or "").upper())
        if hasattr(sp, "price_precision") and isinstance(sp.price_precision, int):
            spec = sp

    if spec is not None:
        prec = min(8, max(2, spec.price_precision + extra_decimals))
        return round(v, prec)

    ref_p = float(reference_price) if (reference_price is not None and reference_price > 0) else abs(v)
    if ref_p < 0.001:
        base_dec = 8
    elif ref_p < 0.01:
        base_dec = 7
    elif ref_p < 0.1:
        base_dec = 6
    elif ref_p < 1.0:
        base_dec = 5
    elif ref_p < 10.0:
        base_dec = 4
    else:
        base_dec = 2
    return round(v, min(8, base_dec + extra_decimals))
