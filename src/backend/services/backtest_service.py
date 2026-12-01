import math
import logging
from typing import Any, Dict, List, Optional

from src.backend.agents.macro_agent import MacroSentimentAgent
from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.config.settings import Config
from src.backend.utils.indicators import (
    calculate_atr,
    calculate_ema,
    calculate_rsi,
    detect_fvg_directional,
    detect_order_block_directional,
)

logger = logging.getLogger("BacktestService")


class BacktestService:
    """
    Event-driven 15m OHLCV Candle Backtester (0 LLM calls, zero look-ahead bias).
    Reuses shared indicators and deterministic Risk/Quant/Macro rules with realistic fees & slippage.
    """

    TAKER_FEE_RATE = 0.0004  # 0.04% per side
    SLIPPAGE_RATE = 0.0002   # 0.02% entry/exit slippage

    def __init__(self, binance_client: Any, data_fetcher: Optional[Any] = None, config: Optional[Config] = None):
        self.client = binance_client
        self.data_fetcher = data_fetcher
        self.config = config or Config()
        self.macro_agent = MacroSentimentAgent(None)
        self.quant_agent = QuantStrategyAgent(None)
        self.risk_agent = RiskVetoAgent(
            None,
            risk_per_trade_pct=self.config.RISK_PER_TRADE_PCT,
            max_daily_drawdown_pct=self.config.MAX_DAILY_DRAWDOWN_PCT,
            min_rr_ratio=self.config.MIN_RR_RATIO,
            leverage=self.config.LEVERAGE,
            dynamic_leverage_enabled=self.config.DYNAMIC_LEVERAGE_ENABLED,
            min_leverage=self.config.MIN_LEVERAGE,
            max_leverage=self.config.MAX_LEVERAGE,
            leverage_safety_buffer=self.config.LEVERAGE_SAFETY_BUFFER,
            macro_directional_lock_enabled=self.config.MACRO_DIRECTIONAL_LOCK_ENABLED,
            asian_session_defense_enabled=False,
            min_sl_pct=self.config.MIN_SL_PCT,
            max_sl_pct=self.config.MAX_SL_PCT,
            max_risk_usdt=self.config.MAX_RISK_PER_TRADE_USDT,
        )

    async def _load_candles(self, symbol: str, days: int) -> tuple[List[Dict[str, float]], str]:
        target_bars = min(max(days, 1) * 96, 1500)
        candles: List[Dict[str, float]] = []
        source = "cached_buffer"

        is_banned = bool(hasattr(self.client, "is_banned") and self.client.is_banned())
        if not is_banned and hasattr(self.client, "get_klines"):
            try:
                raw = await self.client.get_klines(symbol=symbol, interval="15m", limit=target_bars)
                if raw and isinstance(raw, list):
                    for k in raw:
                        candles.append({
                            "t": int(k[0]),
                            "o": float(k[1]),
                            "h": float(k[2]),
                            "l": float(k[3]),
                            "c": float(k[4]),
                            "v": float(k[5]),
                        })
                    if candles:
                        source = "binance_klines"
            except Exception as e:
                logger.warning(f"Backtest REST klines unavailable for {symbol}: {e}")

        if len(candles) < 40 and self.data_fetcher and hasattr(self.data_fetcher, "get_candle_buffer"):
            buf = self.data_fetcher.get_candle_buffer(symbol)
            if buf:
                candles = [
                    {
                        "t": int(k.get("t", 0)),
                        "o": float(k["o"]),
                        "h": float(k["h"]),
                        "l": float(k["l"]),
                        "c": float(k["c"]),
                        "v": float(k["v"]),
                    }
                    for k in buf
                ]
                source = "cached_buffer"

        return candles, source

    async def run(
        self,
        symbol: str = "SOLUSDT",
        days: int = 14,
        initial_equity: float = 100.0,
        strategy: str = "SMC_Trend_v1",
    ) -> Dict[str, Any]:
        sym = (symbol or "SOLUSDT").upper()
        if sym == "ALL":
            sym = getattr(self.config, "SYMBOL", "SOLUSDT") or "SOLUSDT"
        start_eq = max(10.0, float(initial_equity or 100.0))

        candles, source = await self._load_candles(sym, days)
        if len(candles) < 40:
            return {
                "strategy": strategy,
                "symbol": sym,
                "days": days,
                "initial_equity": round(start_eq, 2),
                "final_equity": round(start_eq, 2),
                "win_rate": 0.0,
                "net_pnl": 0.0,
                "total_trades": 0,
                "max_drawdown": 0.0,
                "profit_factor": 0.0,
                "expectancy": 0.0,
                "sharpe_ratio": 0.0,
                "fees_paid": 0.0,
                "equity_curve": [{"index": 0, "equity": round(start_eq, 2)}],
                "data_source": source,
            }

        warmup = min(200, max(30, len(candles) // 3))
        equity = start_eq
        peak_eq = start_eq
        max_dd_pct = 0.0
        total_fees = 0.0
        trade_pnls: List[float] = []
        equity_curve: List[Dict[str, Any]] = [{"index": 0, "equity": round(equity, 2)}]

        open_pos: Optional[Dict[str, Any]] = None
        cooldown_until_idx = -1
        be_r = getattr(self.config, "BREAKEVEN_R_MULT", 0.85)
        trail_r = getattr(self.config, "TRAILING_STOP_R_MULT", 1.5)
        trail_atr_mult = getattr(self.config, "TRAILING_STOP_ATR_MULT", 1.2)
        max_hold_bars = int(self.config.get_max_holding_hours(sym) * 4)

        closes_all = [c["c"] for c in candles]
        highs_all = [c["h"] for c in candles]
        lows_all = [c["l"] for c in candles]
        vols_all = [c["v"] for c in candles]
        sym_spec = self.client.get_symbol_spec(sym) if hasattr(self.client, "get_symbol_spec") else None

        for i in range(warmup, len(candles)):
            bar = candles[i]
            closes = closes_all[: i + 1]
            highs = highs_all[: i + 1]
            lows = lows_all[: i + 1]
            vols = vols_all[: i + 1]
            atr = calculate_atr(highs, lows, closes, 14, fallback_default=bar["c"] * 0.01)

            # 1. Manage Open Position
            if open_pos is not None:
                side = open_pos["side"]
                ep = open_pos["entry_price"]
                sl = open_pos["stop_loss"]
                tp = open_pos["take_profit"]
                qty = open_pos["qty"]
                sl_dist = open_pos["initial_sl_dist"]
                bars_held = i - open_pos["entry_idx"]

                if side == "LONG":
                    open_pos["peak_price"] = max(open_pos["peak_price"], bar["h"])
                    gain_dist = bar["c"] - ep
                    peak_dist = open_pos["peak_price"] - ep
                else:
                    open_pos["peak_price"] = min(open_pos["peak_price"], bar["l"])
                    gain_dist = ep - bar["c"]
                    peak_dist = ep - open_pos["peak_price"]

                # Intrabar SL/TP check (conservative: SL checked before TP)
                exit_p: Optional[float] = None
                if side == "LONG":
                    if bar["l"] <= sl:
                        exit_p = sl * (1.0 - self.SLIPPAGE_RATE)
                    elif bar["h"] >= tp:
                        exit_p = tp
                else:
                    if bar["h"] >= sl:
                        exit_p = sl * (1.0 + self.SLIPPAGE_RATE)
                    elif bar["l"] <= tp:
                        exit_p = tp

                # Stagnation exit check
                r_now = gain_dist / sl_dist if sl_dist > 0 else 0.0
                if exit_p is None and bars_held >= max_hold_bars and r_now >= self.config.STAGNATION_MIN_PROFIT_R:
                    exit_p = bar["c"] * (1.0 - self.SLIPPAGE_RATE if side == "LONG" else 1.0 + self.SLIPPAGE_RATE)
                elif exit_p is None and bars_held >= int(self.config.MAX_ABSOLUTE_HOLDING_HOURS * 4):
                    exit_p = bar["c"] * (1.0 - self.SLIPPAGE_RATE if side == "LONG" else 1.0 + self.SLIPPAGE_RATE)

                if exit_p is not None:
                    gross = (exit_p - ep) * qty if side == "LONG" else (ep - exit_p) * qty
                    exit_fee = abs(exit_p * qty) * self.TAKER_FEE_RATE
                    net = gross - open_pos["entry_fee"] - exit_fee
                    total_fees += open_pos["entry_fee"] + exit_fee
                    equity += net
                    trade_pnls.append(net)
                    peak_eq = max(peak_eq, equity)
                    if peak_eq > 0:
                        max_dd_pct = max(max_dd_pct, ((peak_eq - equity) / peak_eq) * 100.0)
                    equity_curve.append({"index": len(trade_pnls), "equity": round(equity, 2)})
                    open_pos = None
                    cooldown_until_idx = i + 2  # 30m post-trade cooldown (2 x 15m bars)
                    continue

                # Ratchet BE (0.85R) & Trailing (1.5R)
                peak_r = peak_dist / sl_dist if sl_dist > 0 else 0.0
                fee_buf = max(ep * 0.0008, atr * 0.08)
                if r_now >= be_r and not open_pos["be_set"]:
                    be_p = ep + fee_buf if side == "LONG" else ep - fee_buf
                    if (side == "LONG" and be_p > open_pos["stop_loss"]) or (side == "SHORT" and be_p < open_pos["stop_loss"]):
                        open_pos["stop_loss"] = be_p
                        open_pos["be_set"] = True
                if peak_r >= trail_r:
                    t_dist = atr * trail_atr_mult
                    cand_sl = (open_pos["peak_price"] - t_dist) if side == "LONG" else (open_pos["peak_price"] + t_dist)
                    if (side == "LONG" and cand_sl > open_pos["stop_loss"]) or (side == "SHORT" and cand_sl < open_pos["stop_loss"]):
                        open_pos["stop_loss"] = cand_sl
                continue

            # 2. Evaluate Entry when flat & outside cooldown
            if i <= cooldown_until_idx or equity <= 5.0:
                continue

            ema_200 = calculate_ema(closes, 200)
            rsi = calculate_rsi(closes, 14)
            vol_sma = sum(vols[-20:]) / min(len(vols), 20)
            p_start = closes[max(0, len(closes) - 96)]
            chg_24h = ((bar["c"] - p_start) / p_start) * 100.0 if p_start > 0 else 0.0
            ema_dist = ((bar["c"] - ema_200) / ema_200) * 100.0 if ema_200 > 0 else 0.0

            fvg = detect_fvg_directional(highs, lows)
            ob = detect_order_block_directional(closes, highs, lows, vols)

            macro_res = await self.macro_agent.evaluate_regime(
                symbol=sym,
                price_24h_change_pct=chg_24h,
                funding_rate=0.0001,
                ema_dist_pct=ema_dist,
            )
            quant_res = await self.quant_agent.analyze_setup(
                symbol=sym,
                price=bar["c"],
                ema_200=ema_200,
                rsi=rsi,
                volume=bar["v"],
                vol_sma=vol_sma,
                atr=atr,
                fvg_detected=fvg["fvg_detected"],
                order_block_detected=ob["order_block_detected"],
                macro_regime=macro_res["regime"],
                max_sl_pct=self.config.MAX_SL_PCT,
                bullish_fvg=fvg["bullish_fvg"],
                bearish_fvg=fvg["bearish_fvg"],
                bullish_ob=ob["bullish_ob"],
                bearish_ob=ob["bearish_ob"],
            )
            if quant_res["action"] == "NEUTRAL":
                continue

            dd_ratio = max(0.0, (peak_eq - equity) / peak_eq) if peak_eq > 0 else 0.0
            risk_res = await self.risk_agent.evaluate_trade(
                symbol=sym,
                action=quant_res["action"],
                entry_price=quant_res["entry_price"],
                stop_loss=quant_res["stop_loss"],
                take_profit=quant_res["take_profit"],
                rr_ratio=quant_res["rr_ratio"],
                total_equity=equity,
                daily_drawdown_pct=dd_ratio,
                open_positions_count=0,
                macro_regime=macro_res["regime"],
                setup_confluence={
                    "ema_200_aligned": (bar["c"] > ema_200 and quant_res["action"] == "LONG") or (bar["c"] < ema_200 and quant_res["action"] == "SHORT"),
                    "rsi": rsi,
                },
                symbol_spec=sym_spec,
                max_sl_pct=self.config.MAX_SL_PCT,
            )
            if risk_res["decision"] != "APPROVED" or risk_res["recommended_qty"] <= 0:
                continue

            qty = float(risk_res["recommended_qty"])
            fill_p = bar["c"] * (1.0 + self.SLIPPAGE_RATE if quant_res["action"] == "LONG" else 1.0 - self.SLIPPAGE_RATE)
            entry_fee = abs(fill_p * qty) * self.TAKER_FEE_RATE
            sl_dist = abs(fill_p - quant_res["stop_loss"])
            if sl_dist <= 0:
                continue

            open_pos = {
                "side": quant_res["action"],
                "entry_price": fill_p,
                "stop_loss": quant_res["stop_loss"],
                "take_profit": quant_res["take_profit"],
                "qty": qty,
                "initial_sl_dist": sl_dist,
                "peak_price": fill_p,
                "be_set": False,
                "entry_idx": i,
                "entry_fee": entry_fee,
            }

        total_trades = len(trade_pnls)
        wins = [p for p in trade_pnls if p > 0]
        losses = [p for p in trade_pnls if p < 0]
        gross_win = sum(wins)
        gross_loss = abs(sum(losses))
        win_rate = round((len(wins) / total_trades) * 100.0, 1) if total_trades > 0 else 0.0
        net_pnl = round(equity - start_eq, 2)
        profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else (round(gross_win, 2) if gross_win > 0 else 0.0)
        expectancy = round(sum(trade_pnls) / total_trades, 2) if total_trades > 0 else 0.0

        sharpe = 0.0
        if total_trades >= 2:
            mean_r = sum(trade_pnls) / total_trades
            var_r = sum((p - mean_r) ** 2 for p in trade_pnls) / (total_trades - 1)
            std_r = math.sqrt(var_r)
            if std_r > 0:
                sharpe = round((mean_r / std_r) * math.sqrt(total_trades), 2)

        return {
            "strategy": strategy,
            "symbol": sym,
            "days": days,
            "initial_equity": round(start_eq, 2),
            "final_equity": round(equity, 2),
            "win_rate": win_rate,
            "net_pnl": net_pnl,
            "total_trades": total_trades,
            "max_drawdown": round(max_dd_pct, 2),
            "profit_factor": profit_factor,
            "expectancy": expectancy,
            "sharpe_ratio": sharpe,
            "fees_paid": round(total_fees, 4),
            "equity_curve": equity_curve,
            "data_source": source,
        }
