from decimal import ROUND_CEILING, ROUND_FLOOR
import logging
from typing import Dict, Any, Optional
from src.backend.agents.llm_client import LLMClient
from src.backend.utils.precision import quantize_qty_to_step, step_to_precision

logger = logging.getLogger("RiskVetoAgent")


class RiskVetoAgent:
    """Institutional Risk Controller with absolute Veto power over trade execution."""

    def __init__(
        self,
        client: Optional[LLMClient] = None,
        risk_per_trade_pct: float = 0.015,
        max_daily_drawdown_pct: float = 0.04,
        min_rr_ratio: float = 2.0,
        leverage: int = 5,
        max_margin_usage_pct: float = 0.50,
        dynamic_leverage_enabled: bool = True,
        min_leverage: int = 2,
        max_leverage: int = 5,
        leverage_safety_buffer: float = 0.075,
        macro_directional_lock_enabled: bool = True,
        asian_session_defense_enabled: bool = True,
        asian_session_risk_multiplier: float = 0.5,
        min_sl_pct: Optional[float] = None,
        max_sl_pct: Optional[float] = None,
        max_risk_usdt: Optional[float] = None
    ):
        self.client = client
        self.name = "RiskVetoAgent"
        self.role = "Chief Risk Officer & Veto Gatekeeper"
        self.risk_per_trade_pct = risk_per_trade_pct
        self.max_daily_drawdown_pct = max_daily_drawdown_pct
        self.min_rr_ratio = min_rr_ratio
        self.leverage = leverage
        self.max_margin_usage_pct = max_margin_usage_pct
        self.dynamic_leverage_enabled = dynamic_leverage_enabled
        self.min_leverage = min_leverage
        self.max_leverage = max_leverage
        self.leverage_safety_buffer = leverage_safety_buffer
        self.macro_directional_lock_enabled = macro_directional_lock_enabled
        self.asian_session_defense_enabled = asian_session_defense_enabled
        self.asian_session_risk_multiplier = asian_session_risk_multiplier
        self.min_sl_pct = min_sl_pct if min_sl_pct is not None else 0.0
        self.max_sl_pct = max_sl_pct if max_sl_pct is not None else 0.0
        self.max_risk_usdt = max_risk_usdt if max_risk_usdt is not None else float("inf")

    async def evaluate_trade(
        self,
        symbol: str,
        action: str,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        rr_ratio: float,
        total_equity: float,
        daily_drawdown_pct: float,
        open_positions_count: int,
        macro_regime: str,
        leverage: Optional[int] = None,
        retrospective_context: str = "",  # Kept for coordinator API compatibility; deterministic risk ignores narrative memory
        consecutive_losses: int = 0,
        time_since_last_loss: Optional[float] = None,
        is_asia: Optional[bool] = None,
        quant_reasoning: str = "",  # Kept for coordinator API compatibility; deterministic risk validates numbers only
        setup_confluence: Optional[Dict[str, Any]] = None,
        symbol_spec: Optional[Any] = None,
        max_sl_pct: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Validates trade against drawdown limit, minimum RR, and capital allocation.
        Calculates volatility-adjusted position size and caps by maximum allowable margin.
        Computes dynamic adaptive leverage (2x-5x per BR-022) based on Stop Loss distance to prevent liquidation.
        """
        # Hard Rule 0: Consecutive Loss Circuit Breaker
        # If the bot experienced >= 2 consecutive losses within 2 hours, pause trading to prevent death by chop!
        try:
            consec = int(consecutive_losses)
        except Exception:
            consec = 0

        try:
            ts_loss = float(time_since_last_loss) if time_since_last_loss is not None else None
        except Exception:
            ts_loss = None

        if consec >= 2 and (ts_loss is not None and ts_loss < 7200.0):
            remaining_pause_min = max(1.0, (7200.0 - ts_loss) / 60.0)
            return {
                "decision": "VETO",
                "reason": f"HARD VETO: Consecutive loss circuit breaker active ({consec} consecutive losses). Pausing trading for {remaining_pause_min:.0f} more minutes to protect capital against market chop.",
                "recommended_qty": 0.0,
                "recommended_leverage": self.leverage
            }

        # Hard Rule 0.5: Macro-Regime Directional Alignment Gate (BR-020 & BR-024)
        # Aligned with QuantStrategyAgent: extreme exhaustion reversals (RSI <= 25 or >= 75) are permitted only when explicitly indicated in setup_confluence.
        rsi_val = float(setup_confluence.get("rsi", 50.0)) if setup_confluence else 50.0
        if self.macro_directional_lock_enabled:
            if action == "SHORT" and macro_regime == "BULLISH" and rsi_val < 75.0:
                return {
                    "decision": "VETO",
                    "reason": "HARD VETO (BR-020): Prohibited counter-trend short against dominant macro BULLISH regime.",
                    "recommended_qty": 0.0,
                    "recommended_leverage": self.leverage
                }
            elif action == "LONG" and macro_regime == "BEARISH" and rsi_val > 25.0:
                return {
                    "decision": "VETO",
                    "reason": "HARD VETO (BR-020): Prohibited counter-trend long against dominant macro BEARISH regime.",
                    "recommended_qty": 0.0,
                    "recommended_leverage": self.leverage
                }
            elif (
                action == "SHORT"
                and macro_regime == "VOLATILE_SIDEWAYS"
                and setup_confluence
                and not setup_confluence.get("ema_200_aligned", True)
                and float(setup_confluence.get("rsi", 50.0)) < 70.0
            ):
                return {
                    "decision": "VETO",
                    "reason": "HARD VETO (BR-024): Prohibited short against EMA200 in VOLATILE_SIDEWAYS regime to eliminate whipsaw wick stop-outs.",
                    "recommended_qty": 0.0,
                    "recommended_leverage": self.leverage
                }
            elif (
                action == "LONG"
                and macro_regime == "VOLATILE_SIDEWAYS"
                and setup_confluence
                and not setup_confluence.get("ema_200_aligned", True)
                and float(setup_confluence.get("rsi", 50.0)) > 30.0
            ):
                return {
                    "decision": "VETO",
                    "reason": "HARD VETO (BR-024): Prohibited long against EMA200 in VOLATILE_SIDEWAYS regime to eliminate whipsaw wick stop-outs.",
                    "recommended_qty": 0.0,
                    "recommended_leverage": self.leverage
                }

        # Hard Rule 1: Killswitch check
        if daily_drawdown_pct >= self.max_daily_drawdown_pct:
            return {
                "decision": "VETO",
                "reason": f"HARD VETO: Daily drawdown ({daily_drawdown_pct*100:.2f}%) reached max limit ({self.max_daily_drawdown_pct*100:.1f}%).",
                "recommended_qty": 0.0,
                "recommended_leverage": self.leverage
            }

        # Hard Rule 2: Minimum RR check
        if rr_ratio < self.min_rr_ratio:
            return {
                "decision": "VETO",
                "reason": f"HARD VETO: RR ratio ({rr_ratio:.2f}) is below mandatory minimum ({self.min_rr_ratio:.1f}).",
                "recommended_qty": 0.0,
                "recommended_leverage": self.leverage
            }

        # Hard Rule 3: Single active position limit for safety
        if open_positions_count >= 1:
            return {
                "decision": "VETO",
                "reason": "HARD VETO: Maximum concurrent positions limit reached (1 active position).",
                "recommended_qty": 0.0,
                "recommended_leverage": self.leverage
            }

        # Calculate position size & dynamic adaptive safe leverage
        sl_distance = abs(entry_price - stop_loss)
        if sl_distance <= 0:
            return {
                "decision": "VETO",
                "reason": "HARD VETO: Stop loss distance is zero.",
                "recommended_qty": 0.0,
                "recommended_leverage": self.leverage
            }

        sl_distance_pct = sl_distance / entry_price if entry_price > 0 else 0.0

        # Hard Rule 2.5: Anti-Noise Minimum Stop Loss Floor (BR-022, TR-028)
        # Apply 1e-5 epsilon tolerance to eliminate sub-penny floating-point truncation false alarms
        if self.min_sl_pct > 0 and sl_distance_pct < (self.min_sl_pct - 1e-5):
            return {
                "decision": "VETO",
                "reason": f"HARD VETO (BR-022): Stop loss distance ({sl_distance_pct*100:.2f}%) is below mandatory safety floor ({self.min_sl_pct*100:.2f}%). Prevents noise wicking and lot size explosion.",
                "recommended_qty": 0.0,
                "recommended_leverage": self.leverage
            }

        effective_max_sl_pct = max_sl_pct if max_sl_pct is not None else self.max_sl_pct
        if effective_max_sl_pct > 0 and sl_distance_pct > (effective_max_sl_pct + 1e-5):
            return {
                "decision": "VETO",
                "reason": f"HARD VETO: Stop loss distance ({sl_distance_pct*100:.2f}%) exceeds maximum allowed SL ceiling ({effective_max_sl_pct*100:.2f}%).",
                "recommended_qty": 0.0,
                "recommended_leverage": self.leverage
            }

        if total_equity <= 25.0:
            # For $10.00 micro-capital tier, lock leverage at max_leverage (5x) so 50% margin ($5.00) yields full $25.00 notional capacity
            active_leverage = self.max_leverage
        elif self.dynamic_leverage_enabled and sl_distance_pct > 0:
            # Dynamic adaptive safe leverage formula: clamp(round(buffer / sl_distance_pct), min, max)
            # Strictly capped at max_leverage (5x by BR-022)
            raw_leverage = round(self.leverage_safety_buffer / sl_distance_pct)
            active_leverage = max(self.min_leverage, min(self.max_leverage, int(raw_leverage)))
        else:
            active_leverage = leverage or self.leverage

        # Dynamic Capital-Tiered Risk Sizing:
        # Micro accounts (<= $150, e.g. $100 modal): Use 1.5% risk ($1.50) so orders easily meet Binance lot sizes.
        # Standard accounts (> $150, e.g. ~$3,660 modal): Use target risk (0.28% -> ~$10.24 loss).
        if total_equity <= 150.0:
            effective_risk_pct = max(self.risk_per_trade_pct, 0.015)
        else:
            effective_risk_pct = self.risk_per_trade_pct

        # Asian Session Low-Liquidity Risk Throttling (BR-021)
        if is_asia is None:
            from datetime import datetime, timezone
            now_utc = datetime.now(timezone.utc)
            utc_hour = now_utc.hour + (now_utc.minute / 60.0)
            in_asia_window = 0.0 <= utc_hour < 6.0
        else:
            in_asia_window = is_asia

        if self.asian_session_defense_enabled and in_asia_window:
            effective_risk_pct = effective_risk_pct * self.asian_session_risk_multiplier
            logger.info(
                f"[RiskVetoAgent] Asian Session Low-Liquidity Defense (BR-021) active. "
                f"Throttled risk by {self.asian_session_risk_multiplier*100:.0f}% (Effective Risk: {effective_risk_pct*100:.3f}%)."
            )

        # Absolute Dollar Risk Ceiling (BR-023)
        raw_risk_amount = total_equity * effective_risk_pct
        risk_amount_usdt = min(raw_risk_amount, self.max_risk_usdt)
        recommended_qty = round(risk_amount_usdt / sl_distance, 4)

        # Hard Rule 4: Dynamic Margin Allocation & Capital Preservation (BR-008)
        # Prevent "Margin is insufficient" (-2019) by capping notional position value
        # to a safe percentage of available equity (default max 50% margin allocation)
        max_allowed_margin = total_equity * self.max_margin_usage_pct
        max_allowed_notional = max_allowed_margin * active_leverage
        max_allowed_qty = max_allowed_notional / entry_price if entry_price > 0 else 0.0

        if recommended_qty > max_allowed_qty:
            logger.info(
                f"[RiskVetoAgent] Capping position size from {recommended_qty} to {max_allowed_qty:.4f} "
                f"to respect max {self.max_margin_usage_pct*100:.0f}% margin allocation at {active_leverage}x leverage."
            )
            recommended_qty = round(max_allowed_qty, 4)

        # Dynamic exchange symbol_spec or fallback minimum contract step size check
        spec_step = None
        spec_min_qty = None
        spec_min_notional = 0.0
        spec_qty_prec = 4
        raw_prec = None
        if symbol_spec is not None:
            if isinstance(symbol_spec, dict):
                spec_step = symbol_spec.get("step_size")
                spec_min_qty = symbol_spec.get("min_qty")
                spec_min_notional = float(symbol_spec.get("min_notional") or 0.0)
                raw_prec = symbol_spec.get("qty_precision")
                if raw_prec is None:
                    raw_prec = symbol_spec.get("quantity_precision")
            else:
                spec_step = getattr(symbol_spec, "step_size", None)
                spec_min_qty = getattr(symbol_spec, "min_qty", None)
                spec_min_notional = float(getattr(symbol_spec, "min_notional", 0.0) or 0.0)
                raw_prec = getattr(symbol_spec, "qty_precision", None)
                if raw_prec is None:
                    raw_prec = getattr(symbol_spec, "quantity_precision", None)
            if raw_prec is not None:
                spec_qty_prec = int(raw_prec)

        if spec_step and float(spec_step) > 0:
            step_val = float(spec_step)
            spec_qty_prec = step_to_precision(step_val)
            min_qty_floor = float(spec_min_qty) if (spec_min_qty and float(spec_min_qty) > 0) else step_val
            if spec_min_notional > 0 and entry_price > 0:
                min_notional_qty = quantize_qty_to_step(
                    (spec_min_notional * 1.10) / entry_price,
                    step_val,
                    rounding=ROUND_CEILING,
                    qty_precision=spec_qty_prec,
                )
                min_contract_step = max(min_qty_floor, min_notional_qty)
            else:
                min_contract_step = min_qty_floor
        else:
            sym_up = (symbol or "").upper()
            if "BTC" in sym_up:
                min_contract_step = 0.001
            elif "SOL" in sym_up or "XRP" in sym_up:
                min_contract_step = 0.1
            elif any(coin in sym_up for coin in ["DOGE", "ADA", "TRX", "GALA", "PEPE"]):
                min_contract_step = 1.0
            else:
                min_contract_step = 0.01

        effective_step = float(spec_step) if (spec_step and float(spec_step) > 0) else min_contract_step
        derived_prec = step_to_precision(effective_step)
        eff_prec = spec_qty_prec if (spec_step and raw_prec is not None) else derived_prec

        max_promo_risk_pct = 0.030 if total_equity <= 25.0 else 0.025
        if recommended_qty < min_contract_step:
            # Safe Minimum Contract Promotion for micro accounts:
            # If promoting to min_contract_step keeps risk <= 2.5% (or 3.0% for <=$25 micro accounts) of equity
            # and margin <= max_allowed_margin, safely promote to min_contract_step rather than rejecting the trade.
            step_risk = min_contract_step * sl_distance
            step_margin = (min_contract_step * entry_price) / active_leverage if active_leverage > 0 else 0.0
            if step_risk <= (total_equity * max_promo_risk_pct) and step_margin <= max_allowed_margin:
                logger.info(
                    f"[RiskVetoAgent] Promoting position size from {recommended_qty} to minimum contract step {min_contract_step} "
                    f"(Risk: ${step_risk:.2f} <= {max_promo_risk_pct*100:.1f}% equity, Margin: ${step_margin:.2f})."
                )
                recommended_qty = min_contract_step
            else:
                return {
                    "decision": "VETO",
                    "reason": f"HARD VETO: Equity (${total_equity:.2f}) insufficient to allocate initial margin for minimum contract size ({min_contract_step}).",
                    "recommended_qty": 0.0,
                    "recommended_leverage": active_leverage
                }
        else:
            recommended_qty = quantize_qty_to_step(
                recommended_qty,
                effective_step,
                rounding=ROUND_FLOOR,
                min_qty=min_contract_step,
                qty_precision=eff_prec,
            )

        # 100% Deterministic CRO Gatekeeper (0 LLM calls — hard math + BR-020/022/023/024 already verified above)
        return {
            "decision": "APPROVED",
            "reason": (
                f"Deterministic CRO Approved ({active_leverage}x lev, Risk ${risk_amount_usdt:.2f}, "
                f"SL {sl_distance_pct*100:.2f}%, RR {rr_ratio:.2f})."
            ),
            "recommended_qty": recommended_qty,
            "recommended_leverage": active_leverage
        }
