import logging
import math
from typing import Dict, Any, Optional
from src.backend.agents.llm_client import LLMClient

logger = logging.getLogger("QuantStrategyAgent")


class QuantStrategyAgent:
    """Agent responsible for quantitative signal generation and SMC setup synthesis."""

    def __init__(self, client: LLMClient):
        self.client = client
        self.name = "QuantStrategyAgent"
        self.role = "Quantitative & SMC Strategist"

    async def analyze_setup(
        self,
        symbol: str,
        price: float,
        ema_200: float,
        rsi: float,
        volume: float,
        vol_sma: float,
        atr: float,
        fvg_detected: bool = False,
        order_block_detected: bool = False,
        macro_regime: str = "VOLATILE_SIDEWAYS",
        retrospective_context: str = "",
        is_asia: Optional[bool] = None,
        tick_size: Optional[float] = None,
        max_sl_pct: Optional[float] = None,
        min_confidence: float = 0.0,
        bullish_fvg: Optional[bool] = None,
        bearish_fvg: Optional[bool] = None,
        bullish_ob: Optional[bool] = None,
        bearish_ob: Optional[bool] = None
    ) -> Dict[str, Any]:
        """
        Evaluates quantitative indicators, Smart Money Concepts, and historical audit memory to produce trade setup.
        """
        rvol = (volume / vol_sma) if vol_sma > 0 else 1.0
        ema_dist_pct = ((price - ema_200) / ema_200 * 100.0) if ema_200 > 0 else 0.0
        atr_mult = 2.5 if is_asia else 2.0

        system_prompt = """
        You are a senior quantitative crypto futures strategist specialized in Smart Money Concepts (SMC) and Trend Following.
        Analyze the indicators, historical audit feedback, and propose a trade setup.
        You MUST enforce a minimum 1:2 Risk-to-Reward ratio (Take Profit distance >= 2x Stop Loss distance).
        Consider recent post-mortem audit lessons when determining setup conviction and entry timing.
        Respond ONLY with a JSON object in this exact schema:
        {
            "action": "LONG" | "SHORT" | "NEUTRAL",
            "entry_price": float,
            "stop_loss": float,
            "take_profit": float,
            "rr_ratio": float,
            "confidence": float between 0.0 and 1.0,
            "reasoning": "Concise 1-sentence technical setup description"
        }
        """

        retro_block = f"\n=== HISTORICAL AUDIT & RETROSPECTIVE MEMORY ===\n{retrospective_context}\n" if retrospective_context else ""

        prompt = f"""
        Asset: {symbol}
        Current Price: {price}
        EMA 200: {ema_200} (Distance: {ema_dist_pct:+.2f}%)
        RSI (14): {rsi:.2f}
        Current Volume: {volume} (20-SMA: {vol_sma} | RVOL: {rvol:.2f}x)
        ATR (14): {atr:.4f}
        Order Block Detected: {order_block_detected} (Bullish OB: {bool(bullish_ob)}, Bearish OB: {bool(bearish_ob)})
        Fair Value Gap (FVG) Detected: {fvg_detected} (Bullish FVG: {bool(bullish_fvg)}, Bearish FVG: {bool(bearish_fvg)})
        Macro Regime: {macro_regime}
        {retro_block}
        Respond with valid JSON format only.
        """

        res = await self.client.generate_json(prompt, system_prompt) if self.client is not None else None
        if res and "action" in res:
            action = str(res["action"]).upper()
            if action == "NEUTRAL":
                try:
                    conf = float(res.get("confidence")) if res.get("confidence") is not None else 0.0
                except (ValueError, TypeError):
                    conf = 0.0
                return {
                    "action": "NEUTRAL",
                    "entry_price": price,
                    "stop_loss": price,
                    "take_profit": price,
                    "rr_ratio": 0.0,
                    "confidence": conf,
                    "reasoning": str(res.get("reasoning") or "Market in consolidation; no clear SMC/trend setup.")
                }
            elif action in ["LONG", "SHORT"]:
                # Anti-Exhaustion & Anti-Pucuk Guardrails (BR-016)
                if action == "LONG":
                    if rsi >= 68.0:
                        logger.info(f"[QuantStrategyAgent] Rejected LONG: RSI {rsi:.1f} >= 68.0 is overbought. Preventing top buying.")
                        return {
                            "action": "NEUTRAL",
                            "entry_price": price,
                            "stop_loss": price,
                            "take_profit": price,
                            "rr_ratio": 0.0,
                            "confidence": 0.0,
                            "reasoning": f"Rejected LONG: RSI ({rsi:.1f}) is overbought (>= 68.0). Buying tops is strictly prohibited."
                        }
                    if price > (ema_200 * 1.06):
                        logger.info(f"[QuantStrategyAgent] Rejected LONG: Price {price} stretched >6% above EMA200 ({ema_200}).")
                        return {
                            "action": "NEUTRAL",
                            "entry_price": price,
                            "stop_loss": price,
                            "take_profit": price,
                            "rr_ratio": 0.0,
                            "confidence": 0.0,
                            "reasoning": f"Rejected LONG: Price is stretched >6% above EMA200 without a healthy pullback."
                        }
                    # Macro-Regime Directional Alignment Gate (BR-020: Anti-Countertrend)
                    if macro_regime == "BEARISH" and price <= ema_200 and rsi > 25.0:
                        logger.info(
                            f"[QuantStrategyAgent] Rejected LONG (BR-020): Prohibited counter-trend long "
                            f"in macro BEARISH regime while price ({price}) is below EMA200 ({ema_200}). RSI: {rsi:.1f} > 25.0."
                        )
                        return {
                            "action": "NEUTRAL",
                            "entry_price": price,
                            "stop_loss": price,
                            "take_profit": price,
                            "rr_ratio": 0.0,
                            "confidence": 0.0,
                            "reasoning": f"Rejected LONG (BR-020): Counter-trend long against macro BEARISH regime below EMA200 is prohibited unless RSI <= 25.0 (Current: {rsi:.1f})."
                        }
                    # Sideways Long Trap Gate (BR-024: Anti-Chop Whipsaw)
                    if macro_regime == "VOLATILE_SIDEWAYS" and price < ema_200 and rsi > 30.0:
                        logger.info(
                            f"[QuantStrategyAgent] Rejected LONG (BR-024): Prohibited premature long in "
                            f"VOLATILE_SIDEWAYS regime while price ({price}) is below EMA200 ({ema_200}). RSI: {rsi:.1f} > 30.0."
                        )
                        return {
                            "action": "NEUTRAL",
                            "entry_price": price,
                            "stop_loss": price,
                            "take_profit": price,
                            "rr_ratio": 0.0,
                            "confidence": 0.0,
                            "reasoning": f"Rejected LONG (BR-024): Longing below EMA200 in VOLATILE_SIDEWAYS regime is prohibited unless RSI <= 30.0 (Current: {rsi:.1f})."
                        }
                elif action == "SHORT":
                    if rsi <= 32.0:
                        logger.info(f"[QuantStrategyAgent] Rejected SHORT: RSI {rsi:.1f} <= 32.0 is oversold. Preventing bottom selling.")
                        return {
                            "action": "NEUTRAL",
                            "entry_price": price,
                            "stop_loss": price,
                            "take_profit": price,
                            "rr_ratio": 0.0,
                            "confidence": 0.0,
                            "reasoning": f"Rejected SHORT: RSI ({rsi:.1f}) is oversold (<= 32.0). Shorting bottoms is strictly prohibited."
                        }
                    if price < (ema_200 * 0.94):
                        logger.info(f"[QuantStrategyAgent] Rejected SHORT: Price {price} stretched >6% below EMA200 ({ema_200}).")
                        return {
                            "action": "NEUTRAL",
                            "entry_price": price,
                            "stop_loss": price,
                            "take_profit": price,
                            "rr_ratio": 0.0,
                            "confidence": 0.0,
                            "reasoning": f"Rejected SHORT: Price is stretched >6% below EMA200 without a healthy pullback."
                        }
                    # Macro-Regime Directional Alignment Gate (BR-020: Anti-Countertrend)
                    if macro_regime == "BULLISH" and price >= ema_200 and rsi < 75.0:
                        logger.info(
                            f"[QuantStrategyAgent] Rejected SHORT (BR-020): Prohibited counter-trend short "
                            f"in macro BULLISH regime while price ({price}) is above EMA200 ({ema_200}). RSI: {rsi:.1f} < 75.0."
                        )
                        return {
                            "action": "NEUTRAL",
                            "entry_price": price,
                            "stop_loss": price,
                            "take_profit": price,
                            "rr_ratio": 0.0,
                            "confidence": 0.0,
                            "reasoning": f"Rejected SHORT (BR-020): Counter-trend short against macro BULLISH regime above EMA200 is prohibited unless RSI >= 75.0 (Current: {rsi:.1f})."
                        }
                    # Sideways Short Trap Gate (BR-024: Anti-Chop Whipsaw)
                    if macro_regime == "VOLATILE_SIDEWAYS" and price >= ema_200 and rsi < 70.0:
                        logger.info(
                            f"[QuantStrategyAgent] Rejected SHORT (BR-024): Prohibited premature short in "
                            f"VOLATILE_SIDEWAYS regime while price ({price}) is at/above EMA200 ({ema_200}). RSI: {rsi:.1f} < 70.0."
                        )
                        return {
                            "action": "NEUTRAL",
                            "entry_price": price,
                            "stop_loss": price,
                            "take_profit": price,
                            "rr_ratio": 0.0,
                            "confidence": 0.0,
                            "reasoning": f"Rejected SHORT (BR-024): Shorting at/above EMA200 in VOLATILE_SIDEWAYS regime is prohibited unless RSI >= 70.0 (Current: {rsi:.1f})."
                        }

                safe_atr = max(atr, price * 0.005)
                default_sl = price - atr_mult * safe_atr if action == "LONG" else price + atr_mult * safe_atr
                default_tp = price + (2.0 * atr_mult) * safe_atr if action == "LONG" else price - (2.0 * atr_mult) * safe_atr

                try:
                    sl_val = res.get("stop_loss")
                    sl = float(sl_val) if sl_val is not None else default_sl
                except (ValueError, TypeError):
                    sl = default_sl

                try:
                    tp_val = res.get("take_profit")
                    tp = float(tp_val) if tp_val is not None else default_tp
                except (ValueError, TypeError):
                    tp = default_tp

                try:
                    ep_val = res.get("entry_price")
                    entry = float(ep_val) if ep_val is not None else price
                except (ValueError, TypeError):
                    entry = price

                try:
                    conf_val = res.get("confidence")
                    conf = float(conf_val) if conf_val is not None else 0.7
                except (ValueError, TypeError):
                    conf = 0.7

                if min_confidence > 0.0 and conf < min_confidence:
                    return {
                        "action": "NEUTRAL",
                        "entry_price": price,
                        "stop_loss": price,
                        "take_profit": price,
                        "rr_ratio": 0.0,
                        "confidence": conf,
                        "reasoning": f"Rejected {action}: Setup confidence ({conf:.2f}) is below minimum threshold ({min_confidence:.2f})."
                    }

                anchor_price = entry if entry > 0 else price
                min_sl_dist = max(safe_atr * atr_mult, anchor_price * 0.015)  # Minimum 1.5% distance floor anchored to entry (BR-022, TR-028)
                if tick_size and float(tick_size) > 0:
                    dec = max(0, -int(math.floor(math.log10(float(tick_size)))))
                    tick = float(tick_size)
                else:
                    dec = 7 if anchor_price < 0.001 else (6 if anchor_price < 0.01 else (5 if anchor_price < 0.1 else (4 if anchor_price < 1.0 else (3 if anchor_price < 10.0 else 2))))
                    tick = 10 ** -dec

                # Deterministic Mathematical Bracket Clamping (BR-003, BR-022, TR-028 & ADR-019)
                min_rr = 2.0
                if action == "LONG":
                    if sl >= entry or (entry - sl) < min_sl_dist:
                        sl = round(entry - min_sl_dist, dec)
                    # Guaranteed floor verification after rounding (TR-028)
                    _iters = 0
                    while entry > 0 and (entry - sl) / entry < 0.015 and _iters < 25:
                        sl = round(sl - tick, dec)
                        _iters += 1
                    if max_sl_pct and max_sl_pct > 0 and entry > 0 and ((entry - sl) / entry) > max_sl_pct:
                        sl = round(entry * (1.0 - max_sl_pct), dec)
                    sl_dist = round(entry - sl, dec)
                    min_required_tp = round(entry + (min_rr * sl_dist), dec)
                    # If LLM generated TP is below 2.0 RR, snap/clamp to at least min_required_tp
                    if tp < min_required_tp:
                        tp = min_required_tp
                    rr = (tp - entry) / sl_dist if sl_dist > 0 else 2.0
                else:  # SHORT
                    if sl <= entry or (sl - entry) < min_sl_dist:
                        sl = round(entry + min_sl_dist, dec)
                    # Guaranteed floor verification after rounding (TR-028)
                    _iters = 0
                    while entry > 0 and (sl - entry) / entry < 0.015 and _iters < 25:
                        sl = round(sl + tick, dec)
                        _iters += 1
                    if max_sl_pct and max_sl_pct > 0 and entry > 0 and ((sl - entry) / entry) > max_sl_pct:
                        sl = round(entry * (1.0 + max_sl_pct), dec)
                    sl_dist = round(sl - entry, dec)
                    min_required_tp = round(entry - (min_rr * sl_dist), dec)
                    # If LLM generated TP is above 2.0 RR (closer than 2x), snap/clamp to at least min_required_tp
                    if tp > min_required_tp:
                        tp = min_required_tp
                    rr = (entry - tp) / sl_dist if sl_dist > 0 else 2.0

                return {
                    "action": action,
                    "entry_price": entry,
                    "stop_loss": round(sl, dec),
                    "take_profit": round(tp, dec),
                    "rr_ratio": round(rr, 2),
                    "confidence": conf,
                    "reasoning": str(res.get("reasoning") or "SMC & Indicator confluence")
                }

        # Deterministic Algorithmic Fallback
        logger.info("Using algorithmic rule-based fallback for Quant Strategy.")
        safe_atr = max(atr, price * 0.005)
        safe_sl_dist = max(safe_atr * atr_mult, price * 0.015)  # Minimum 1.5% distance floor (BR-022)
        if tick_size and float(tick_size) > 0:
            dec = max(0, -int(math.floor(math.log10(float(tick_size)))))
            tick = float(tick_size)
        else:
            dec = 7 if price < 0.001 else (6 if price < 0.01 else (5 if price < 0.1 else (4 if price < 1.0 else (3 if price < 10.0 else 2))))
            tick = 10 ** -dec

        is_bull_smc = (bullish_fvg if bullish_fvg is not None else fvg_detected) and (bullish_ob if bullish_ob is not None else order_block_detected)
        is_bear_smc = (bearish_fvg if bearish_fvg is not None else fvg_detected) and (bearish_ob if bearish_ob is not None else order_block_detected)

        if ((price > ema_200 and 42.0 <= rsi <= 65.0 and rvol > 1.2 and price <= ema_200 * 1.06 and macro_regime != "BEARISH") or 
            (is_bull_smc and macro_regime == "BULLISH" and rsi < 68.0)):
            action = "LONG"
            sl = round(price - safe_sl_dist, dec)
            _iters = 0
            while price > 0 and (price - sl) / price < 0.015 and _iters < 25:
                sl = round(sl - tick, dec)
                _iters += 1
            if max_sl_pct and max_sl_pct > 0 and price > 0 and ((price - sl) / price) > max_sl_pct:
                sl = round(price * (1.0 - max_sl_pct), dec)
            actual_sl_dist = round(price - sl, dec)
            tp = round(price + (2.0 * actual_sl_dist), dec)
            rr = 2.0
            reason = "Bullish SMC confluence: FVG & Order Block retest in bullish regime." if is_bull_smc else "Price above EMA200 with healthy momentum pullback and volume expansion."
        elif ((price < ema_200 and 35.0 <= rsi <= 58.0 and rvol > 1.2 and price >= ema_200 * 0.94 and macro_regime != "BULLISH") or 
              (is_bear_smc and macro_regime == "BEARISH" and rsi > 32.0)):
            action = "SHORT"
            sl = round(price + safe_sl_dist, dec)
            _iters = 0
            while price > 0 and (sl - price) / price < 0.015 and _iters < 25:
                sl = round(sl + tick, dec)
                _iters += 1
            if max_sl_pct and max_sl_pct > 0 and price > 0 and ((sl - price) / price) > max_sl_pct:
                sl = round(price * (1.0 + max_sl_pct), dec)
            actual_sl_dist = round(sl - price, dec)
            tp = round(price - (2.0 * actual_sl_dist), dec)
            rr = 2.0
            reason = "Bearish SMC confluence: FVG & Order Block retest in bearish regime." if is_bear_smc else "Price below EMA200 with healthy momentum pullback and volume expansion."
        else:
            action = "NEUTRAL"
            sl = price
            tp = price
            rr = 0.0
            reason = "Market in consolidation or overextended; waiting for clean pullback to EMA200/SMC zone."

        return {
            "action": action,
            "entry_price": price,
            "stop_loss": sl,
            "take_profit": tp,
            "rr_ratio": rr,
            "confidence": 0.65 if action != "NEUTRAL" else 0.0,
            "reasoning": reason
        }
