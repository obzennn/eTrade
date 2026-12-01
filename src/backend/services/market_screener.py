import asyncio
import logging
import math
import os
import time
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.utils.indicators import (
    calculate_atr,
    calculate_ema,
    calculate_rsi,
    detect_fvg_directional,
    detect_order_block_directional,
)

logger = logging.getLogger("MarketScreener")


class MarketScreener:
    """
    Institutional Multi-Asset Market Screener with Global Session Intelligence & Multi-Stage All-Perp Funnel.
    Supports both Stage 0 -> Stage 1 (!ticker@arr 300+ perps) -> Stage 2 (Top-K deep 15m SMC screening)
    and deterministic watchlist screening with London Session Open intelligence (14:00 WIB / 07:00 UTC).
    """

    DEFAULT_WATCHLIST = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]

    def __init__(
        self,
        binance_client: BinanceFuturesClient,
        watchlist: Optional[List[str]] = None,
        interval: str = "15m",
        btc_min_equity: float = 300.0,
        asian_session_defense_enabled: bool = True,
        asian_session_confluence_min: float = 60.0,
        data_fetcher: Optional[Any] = None,
        report_ttl_seconds: float = 0.0,
        watchlist_mode: Optional[str] = None,
        top_k_limit: int = 12,
        min_24h_quote_volume: float = 1000000.0,
        min_listing_age_days: int = 7
    ):
        self.client = binance_client
        self._explicit_watchlist = watchlist is not None
        self.watchlist = [s.upper() for s in watchlist] if watchlist else list(self.DEFAULT_WATCHLIST)
        self.interval = interval
        self.btc_min_equity = btc_min_equity
        self.asian_session_defense_enabled = asian_session_defense_enabled
        self.asian_session_confluence_min = asian_session_confluence_min
        self.data_fetcher = data_fetcher
        self.candle_store: Dict[str, List[Dict[str, Any]]] = {}
        self.last_scan_time: float = 0.0
        self.latest_report: Optional[Dict[str, Any]] = None
        self.is_scanning = False
        self.report_ttl_seconds: float = report_ttl_seconds
        self.watchlist_mode = (watchlist_mode or os.getenv("WATCHLIST_MODE", "ALL")).upper()
        self.top_k_limit = int(top_k_limit or int(os.getenv("TOP_K_SCREEN_LIMIT", "12")))
        self.min_24h_quote_volume = float(min_24h_quote_volume or float(os.getenv("MIN_24H_QUOTE_VOLUME", "1000000.0")))
        self.min_listing_age_days = int(min_listing_age_days or int(os.getenv("MIN_LISTING_AGE_DAYS", "7")))

    def _round_dynamic(self, symbol: str, val: float, reference_price: Optional[float] = None, extra_decimals: int = 0) -> float:
        """Rounds indicator or price values dynamically using SymbolSpec tick_size or price magnitude (up to 8 decimals)."""
        v = float(val or 0.0)
        if v == 0.0:
            return 0.0
        spec = None
        if hasattr(self.client, "get_symbol_spec"):
            try:
                sp = self.client.get_symbol_spec(symbol)
                if hasattr(sp, "price_precision") and isinstance(sp.price_precision, int):
                    spec = sp
            except Exception:
                spec = None
        elif hasattr(self.client, "symbol_specs") and isinstance(getattr(self.client, "symbol_specs", None), dict):
            sp = self.client.symbol_specs.get((symbol or "").upper())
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

    def get_session_info(self) -> Dict[str, Any]:
        """Calculates current market sessions based on UTC and WIB (UTC+7) time."""
        now_utc = datetime.now(timezone.utc)
        hour_utc = now_utc.hour + (now_utc.minute / 60.0)
        now_wib = now_utc + timedelta(hours=7)

        # Global Session Definitions (UTC)
        is_asia = 0.0 <= hour_utc < 8.0          # 07:00 - 15:00 WIB
        is_london = 7.0 <= hour_utc < 15.0       # 14:00 - 22:00 WIB (Peak Liquidity Open @ 14:00 WIB)
        is_new_york = 13.0 <= hour_utc < 21.0    # 20:00 - 04:00 WIB

        # Determine active primary session
        if is_london and is_new_york:
            active_session = "LONDON / NY OVERLAP (PEAK VOLATILITY)"
        elif is_london:
            active_session = "LONDON SESSION (ACTIVE)"
        elif is_new_york:
            active_session = "NEW YORK SESSION (ACTIVE)"
        elif is_asia:
            active_session = "ASIAN SESSION (ACTIVE)"
        else:
            active_session = "PACIFIC / OFF-PEAK"

        # Check if currently in London pre-market / open window (13:30 - 15:00 WIB)
        is_london_open_prime = 7.0 <= hour_utc <= 8.5

        return {
            "utc_time": now_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "wib_time": now_wib.strftime("%Y-%m-%d %H:%M:%S WIB"),
            "hour_utc": round(hour_utc, 2),
            "active_session": active_session,
            "is_asia": is_asia,
            "is_london": is_london,
            "is_new_york": is_new_york,
            "is_london_open_prime": is_london_open_prime,
            "session_comment": "Prime London Screening window (14:00 WIB)" if is_london_open_prime else "Standard market monitoring"
        }

    async def screen_symbol(self, symbol: str, current_equity: float = 100.0) -> Optional[Dict[str, Any]]:
        """Screens a single symbol across 15m klines and order book with capital gating (TR-034.2)."""
        try:
            closes: List[float] = []
            highs: List[float] = []
            lows: List[float] = []
            volumes: List[float] = []

            # TR-034.2: First priority - read from in-memory DataFetcher buffer (0 REST calls)
            if self.data_fetcher and hasattr(self.data_fetcher, "get_candle_buffer"):
                mem_buf = self.data_fetcher.get_candle_buffer(symbol)
                if mem_buf and len(mem_buf) >= 30:
                    closes = [float(k["c"]) for k in mem_buf]
                    highs = [float(k["h"]) for k in mem_buf]
                    lows = [float(k["l"]) for k in mem_buf]
                    volumes = [float(k["v"]) for k in mem_buf]

            # Second priority - check local candle_store cache
            if not closes and symbol in self.candle_store and len(self.candle_store[symbol]) >= 30:
                stored_buf = self.candle_store[symbol]
                closes = [float(k["c"]) for k in stored_buf]
                highs = [float(k["h"]) for k in stored_buf]
                lows = [float(k["l"]) for k in stored_buf]
                volumes = [float(k["v"]) for k in stored_buf]

            # Third priority - REST fallback only if buffer empty and client not banned (TR-034.3)
            if not closes:
                is_banned = hasattr(self.client, "is_banned") and (self.client.is_banned() is True)
                if is_banned:
                    return None
                try:
                    raw_klines = await self.client.get_klines(symbol=symbol, interval=self.interval, limit=200)
                    if raw_klines and len(raw_klines) >= 30:
                        closes = [float(k[4]) for k in raw_klines]
                        highs = [float(k[2]) for k in raw_klines]
                        lows = [float(k[3]) for k in raw_klines]
                        volumes = [float(k[5]) for k in raw_klines]
                        parsed_candles = [
                            {
                                "t": int(k[0]),
                                "o": float(k[1]),
                                "h": float(k[2]),
                                "l": float(k[3]),
                                "c": float(k[4]),
                                "v": float(k[5]),
                                "T": int(k[6]) if len(k) > 6 else int(k[0]) + 899999,
                                "x": True
                            }
                            for k in raw_klines
                        ]
                        # Cache into candle_store and sync directly into DataFetcher candle_buffers
                        self.candle_store[symbol] = parsed_candles
                        if (
                            self.data_fetcher is not None
                            and hasattr(self.data_fetcher, "candle_buffers")
                            and isinstance(self.data_fetcher.candle_buffers, dict)
                        ):
                            self.data_fetcher.candle_buffers[symbol] = list(parsed_candles)
                            if getattr(self.data_fetcher, "symbol", None) == symbol and not getattr(self.data_fetcher, "klines_buffer", None):
                                self.data_fetcher.klines_buffer = list(parsed_candles)
                except Exception as rest_err:
                    logger.warning(f"Could not fetch REST klines for {symbol}: {rest_err}")
                    return None

            if not closes or len(closes) < 30:
                return None

            current_price = closes[-1]
            candles_24h = 96 if self.interval == "15m" else (24 if self.interval == "1h" else 96)
            p_24h_idx = max(0, len(closes) - candles_24h)
            p_start = closes[p_24h_idx]
            change_24h_pct = ((current_price - p_start) / p_start) * 100 if p_start > 0 else 0.0

            # Technicals: True EMA 200 calculated over candle history
            ema_200 = calculate_ema(closes, 200)
            rsi = calculate_rsi(closes, 14)
            atr = calculate_atr(highs, lows, closes, 14, fallback_default=10.0)
            atr_pct = round((atr / current_price) * 100.0, 2) if current_price > 0 else 0.0
            vol_sma = sum(volumes[-20:]) / min(len(volumes), 20)
            cur_volume = volumes[-1]
            rvol = cur_volume / vol_sma if vol_sma > 0 else 1.0

            # Directional & combined SMC Detection
            fvg_info = detect_fvg_directional(highs, lows)
            ob_info = detect_order_block_directional(closes, highs, lows, volumes)
            fvg_detected = fvg_info["fvg_detected"]
            ob_detected = ob_info["order_block_detected"]

            # Confluence Scoring (-100 to +100)
            score = 0
            # Trend component
            if current_price > ema_200:
                score += 25
            else:
                score -= 25

            # RSI component
            if rsi < 35:
                score += 25
            elif rsi > 65:
                score -= 25
            elif 45 <= rsi <= 55:
                score += 0

            # SMC component
            if ob_detected:
                score += 25 if current_price > ema_200 else -25
            if fvg_detected:
                score += 20 if current_price > ema_200 else -20

            # RVOL component
            if rvol > 1.3:
                score = int(score * 1.2)

            score = max(-100, min(100, score))

            if score >= 40:
                recommendation = "BULLISH SETUP (LONG)"
                bias = "LONG"
            elif score <= -40:
                recommendation = "BEARISH SETUP (SHORT)"
                bias = "SHORT"
            else:
                recommendation = "NEUTRAL / CONSOLIDATION"
                bias = "NEUTRAL"

            # Resolve symbol exchange metadata (SymbolSpec or deterministic fallback)
            spec = None
            if hasattr(self.client, "get_symbol_spec"):
                try:
                    sp = self.client.get_symbol_spec(symbol)
                    if hasattr(sp, "tick_size") and isinstance(sp.tick_size, (int, float)):
                        spec = sp
                except Exception:
                    spec = None
            elif hasattr(self.client, "symbol_specs") and isinstance(getattr(self.client, "symbol_specs", None), dict):
                sp = self.client.symbol_specs.get(symbol.upper())
                if hasattr(sp, "tick_size") and isinstance(sp.tick_size, (int, float)):
                    spec = sp

            if spec is not None:
                tick_size = float(spec.tick_size)
                step_size = float(spec.step_size)
                min_notional = float(spec.min_notional)
            else:
                s_up = symbol.upper()
                if "BTC" in s_up:
                    tick_size, step_size, min_notional = 0.1, 0.001, 100.0
                elif "ETH" in s_up:
                    tick_size, step_size, min_notional = 0.01, 0.01, 20.0
                elif "SOL" in s_up:
                    tick_size, step_size, min_notional = 0.01, 0.1, 5.0
                elif "BNB" in s_up:
                    tick_size, step_size, min_notional = 0.01, 0.01, 5.0
                else:
                    tick_size = 0.0001 if current_price < 1.0 else 0.01
                    step_size = 1.0 if current_price < 1.0 else 0.1
                    min_notional = 5.0

            # Capital-Gated Watchlist Allocation (BR-014 & Stage 0 Micro-Capital Gate)
            capital_eligible = True
            capital_lock_reason = None
            if "BTC" in symbol and current_equity < self.btc_min_equity:
                capital_eligible = False
                capital_lock_reason = (
                    f"Equity (${current_equity:.2f}) is below ${self.btc_min_equity:.0f} minimum threshold. "
                    f"Locked to preserve 1% risk rule on 0.001 BTC lot size."
                )
            elif hasattr(self.client, "evaluate_capital_eligibility"):
                try:
                    res_elig = self.client.evaluate_capital_eligibility(symbol, current_price, current_equity)
                    if isinstance(res_elig, tuple) and len(res_elig) == 3 and isinstance(res_elig[0], bool):
                        is_elig, lock_msg, eff_min_not = res_elig
                        min_notional = float(eff_min_not or min_notional)
                        if not is_elig:
                            capital_eligible = False
                            capital_lock_reason = lock_msg or f"Min notional ${min_notional:.2f} exceeds ${current_equity:.2f} equity capacity."
                except Exception:
                    pass

            quote_volume_24h = round(sum(volumes[-min(len(volumes), 96):]) * current_price, 2)
            if (
                self.data_fetcher is not None
                and hasattr(self.data_fetcher, "market_tickers")
                and isinstance(self.data_fetcher.market_tickers, dict)
            ):
                t_info = self.data_fetcher.market_tickers.get(symbol.upper())
                if isinstance(t_info, dict) and float(t_info.get("quote_volume_24h") or 0.0) > 0:
                    quote_volume_24h = round(float(t_info["quote_volume_24h"]), 2)

            return {
                "symbol": symbol,
                "price": self._round_dynamic(symbol, current_price, reference_price=current_price),
                "change_24h_pct": round(change_24h_pct, 2),
                "rsi": round(rsi, 1),
                "ema_200": self._round_dynamic(symbol, ema_200, reference_price=current_price),
                "ema_status": "ABOVE" if current_price >= ema_200 else "BELOW",
                "atr": self._round_dynamic(symbol, atr, reference_price=current_price, extra_decimals=1),
                "atr_pct": atr_pct,
                "rvol": round(rvol, 2),
                "fvg_detected": fvg_detected,
                "bullish_fvg": fvg_info["bullish_fvg"],
                "bearish_fvg": fvg_info["bearish_fvg"],
                "order_block_detected": ob_detected,
                "bullish_ob": ob_info["bullish_ob"],
                "bearish_ob": ob_info["bearish_ob"],
                "confluence_score": score,
                "bias": bias,
                "recommendation": recommendation,
                "capital_eligible": capital_eligible,
                "capital_lock_reason": capital_lock_reason,
                "min_notional": min_notional,
                "step_size": step_size,
                "tick_size": tick_size,
                "quote_volume_24h": quote_volume_24h,
            }
        except Exception as e:
            logger.error(f"Error screening symbol {symbol}: {e}")
            return None

    def _select_stage1_funnel_candidates(self, current_equity: float) -> Tuple[List[str], int, int]:
        """
        Stage 1 All-Perp Radar Funnel:
        Filters 300+ symbols from client.symbol_specs using !ticker@arr 24h quote volume,
        micro-capital minNotional eligibility, and intraday range/momentum into Top-K candidates.
        Returns (target_symbols, total_universe_count, capital_eligible_count).
        """
        specs = getattr(self.client, "symbol_specs", None)
        has_specs = isinstance(specs, dict) and len(specs) > 0
        if not has_specs or self.watchlist_mode != "ALL" or self._explicit_watchlist:
            return (list(self.watchlist), len(self.watchlist), 0)

        universe_symbols = list(specs.keys())
        total_universe_count = len(universe_symbols)
        market_tickers: Dict[str, Dict[str, Any]] = {}
        if (
            self.data_fetcher is not None
            and hasattr(self.data_fetcher, "market_tickers")
            and isinstance(self.data_fetcher.market_tickers, dict)
        ):
            market_tickers = self.data_fetcher.market_tickers

        capital_eligible_count = 0
        scored_candidates: List[Tuple[str, float]] = []
        locked_fallbacks: List[Tuple[str, float]] = []

        for sym in universe_symbols:
            t_info = market_tickers.get(sym, {}) if isinstance(market_tickers, dict) else {}
            mark_p = float(t_info.get("price") or 0.0)
            if mark_p <= 0 and self.data_fetcher and hasattr(self.data_fetcher, "get_candle_buffer"):
                try:
                    buf = self.data_fetcher.get_candle_buffer(sym)
                    if isinstance(buf, list) and buf and isinstance(buf[-1], dict):
                        mark_p = float(buf[-1].get("c") or 0.0)
                except Exception:
                    pass
            if mark_p <= 0 and sym in self.candle_store and self.candle_store[sym]:
                mark_p = float(self.candle_store[sym][-1].get("c") or 0.0)

            sp = specs[sym]
            eff_min_notional = float(getattr(sp, "min_notional", 5.0) or 5.0)
            eligible = True
            if "BTC" in sym and current_equity < self.btc_min_equity:
                eligible = False
            elif hasattr(self.client, "evaluate_capital_eligibility"):
                try:
                    res = self.client.evaluate_capital_eligibility(sym, mark_p, current_equity)
                    if isinstance(res, tuple) and len(res) == 3 and isinstance(res[0], bool):
                        eligible = res[0]
                        eff_min_notional = float(res[2] or eff_min_notional)
                except Exception:
                    pass

            if not eligible:
                locked_fallbacks.append((sym, eff_min_notional))
                continue

            capital_eligible_count += 1
            q_vol = float(t_info.get("quote_volume_24h") or 0.0)
            if market_tickers and q_vol > 0 and q_vol < self.min_24h_quote_volume:
                continue

            chg_abs = abs(float(t_info.get("change_24h_pct") or 0.0))
            high_24 = float(t_info.get("high_24h") or mark_p)
            low_24 = float(t_info.get("low_24h") or mark_p)
            range_pct = ((high_24 - low_24) / mark_p * 100.0) if mark_p > 0 else chg_abs
            vol_score = math.log10(max(q_vol, 10.0)) if q_vol > 0 else 1.0
            activity_score = (chg_abs * 1.5) + (range_pct * 1.2) + vol_score
            scored_candidates.append((sym, activity_score))

        scored_candidates.sort(key=lambda x: x[1], reverse=True)
        top_k = [sym for sym, _ in scored_candidates[: self.top_k_limit]]

        if not top_k and locked_fallbacks:
            locked_fallbacks.sort(key=lambda x: x[1])
            top_k = [sym for sym, _ in locked_fallbacks[: self.top_k_limit]]

        return (top_k or list(self.watchlist), total_universe_count, capital_eligible_count)

    def _build_fallback_report(self, current_equity: float) -> Dict[str, Any]:
        """Builds a safe capital-gated baseline report during cold-start rate-limit bans (TR-034.3)."""
        session_info = self.get_session_info()
        items = []
        eligible_cnt = 0
        for sym in self.watchlist:
            capital_eligible = True
            capital_lock_reason = None
            min_notional = 100.0 if "BTC" in sym else (20.0 if "ETH" in sym else 5.0)
            step_size = 0.001 if "BTC" in sym else (0.01 if "ETH" in sym else 0.1)
            tick_size = 0.1 if "BTC" in sym else 0.01
            if "BTC" in sym and current_equity < self.btc_min_equity:
                capital_eligible = False
                capital_lock_reason = (
                    f"Equity (${current_equity:.2f}) is below ${self.btc_min_equity:.0f} minimum threshold. "
                    f"Locked to preserve 1% risk rule on 0.001 BTC lot size."
                )
            elif hasattr(self.client, "evaluate_capital_eligibility"):
                try:
                    res_elig = self.client.evaluate_capital_eligibility(sym, 0.0, current_equity)
                    if isinstance(res_elig, tuple) and len(res_elig) == 3 and isinstance(res_elig[0], bool):
                        is_elig, lock_msg, eff_min_not = res_elig
                        min_notional = float(eff_min_not or min_notional)
                        if not is_elig:
                            capital_eligible = False
                            capital_lock_reason = lock_msg
                except Exception:
                    pass
            if capital_eligible:
                eligible_cnt += 1
            items.append({
                "symbol": sym,
                "price": 0.0,
                "change_24h_pct": 0.0,
                "rsi": 50.0,
                "ema_200": 0.0,
                "ema_status": "NEUTRAL",
                "atr": 0.0,
                "atr_pct": 0.0,
                "rvol": 1.0,
                "fvg_detected": False,
                "bullish_fvg": False,
                "bearish_fvg": False,
                "order_block_detected": False,
                "bullish_ob": False,
                "bearish_ob": False,
                "confluence_score": 0,
                "bias": "NEUTRAL",
                "recommendation": "RATE LIMIT COOLDOWN ACTIVE",
                "capital_eligible": capital_eligible,
                "capital_lock_reason": capital_lock_reason,
                "min_notional": min_notional,
                "step_size": step_size,
                "tick_size": tick_size,
                "quote_volume_24h": 0.0,
            })
        return {
            "timestamp": time.time(),
            "session": session_info,
            "current_equity": round(current_equity, 2),
            "btc_min_equity_threshold": self.btc_min_equity,
            "actionable_setup_found": False,
            "total_screened": len(items),
            "total_universe_count": len(items),
            "capital_eligible_count": eligible_cnt,
            "deep_screened_count": len(items),
            "items": items,
            "best_setup": items[0] if items else None
        }

    async def screen_all(self, current_equity: float = 100.0, force: bool = False) -> Dict[str, Any]:
        """Screens symbols sequentially or in-memory via Stage 1 -> Stage 2 funnel with capital qualification (TR-034)."""
        now = time.time()
        # TR-034.4: Cache TTL check to prevent polling amplification (defaults to 0.0 in test/dev, 30s in bot)
        if not force and self.report_ttl_seconds > 0 and self.latest_report and (now - self.last_scan_time < self.report_ttl_seconds):
            return self.latest_report

        if hasattr(self.client, "is_banned") and (self.client.is_banned() is True):
            logger.info("MarketScreener skipping active REST scan during temporary Binance IP rate limit cooldown.")
            if self.latest_report:
                return self.latest_report
            return self._build_fallback_report(current_equity)

        if self.is_scanning:
            if self.latest_report:
                return self.latest_report

        self.is_scanning = True
        try:
            session_info = self.get_session_info()
            specs = getattr(self.client, "symbol_specs", None)
            has_specs = isinstance(specs, dict) and len(specs) > 0
            use_dynamic_funnel = (self.watchlist_mode == "ALL") and has_specs and (not self._explicit_watchlist)

            if use_dynamic_funnel:
                target_symbols, total_universe_count, stage1_eligible_count = self._select_stage1_funnel_candidates(current_equity)
            else:
                target_symbols = list(self.watchlist)
                total_universe_count = len(specs) if has_specs else len(target_symbols)
                stage1_eligible_count = 0

            # TR-034.3: Screen symbols sequentially to eliminate concurrent bursts
            screened_items = []
            for sym in target_symbols:
                res = await self.screen_symbol(sym, current_equity=current_equity)
                if isinstance(res, dict):
                    screened_items.append(res)
                # Small pause if REST fallback was required to eliminate burst spikes
                if not (self.data_fetcher and hasattr(self.data_fetcher, "get_candle_buffer")):
                    await asyncio.sleep(0.05)

            # Partition into capital-eligible vs capital-locked
            eligible_items = [i for i in screened_items if i.get("capital_eligible", True)]
            locked_items = [i for i in screened_items if not i.get("capital_eligible", True)]

            # Sort both partitions by absolute confluence score descending
            eligible_items.sort(key=lambda x: abs(x.get("confluence_score", 0)), reverse=True)
            locked_items.sort(key=lambda x: abs(x.get("confluence_score", 0)), reverse=True)

            # Combined list: capital-eligible candidates first
            sorted_items = eligible_items + locked_items
            capital_eligible_count = stage1_eligible_count if (use_dynamic_funnel and stage1_eligible_count >= len(eligible_items)) else len(eligible_items)

            # Actionable setups with Alpha Tier Priority & Secondary Hurdle Enforcement (BR-024 / TR-030):
            # Primary/Alpha Tier (SOLUSDT & $5-minNotional altcoin perps): threshold is 40.0 (or asian_session_confluence_min=60.0 in Asian session 00:00 - 06:00 UTC).
            # Secondary Major Cap Tier (BTCUSDT, ETHUSDT, BNBUSDT): threshold is elevated to 65.0 (or 75.0 in Asian session).
            hour_utc = session_info.get("hour_utc", 12.0)
            is_asia_tight = (0.0 <= hour_utc < 6.0)
            sol_min_score = self.asian_session_confluence_min if (self.asian_session_defense_enabled and is_asia_tight) else 40.0
            secondary_min_score = max(self.asian_session_confluence_min + 15.0, 75.0) if (self.asian_session_defense_enabled and is_asia_tight) else 65.0

            actionable_eligible = []
            sol_actionable = None

            for item in eligible_items:
                sym = item.get("symbol", "").upper()
                score_abs = abs(item.get("confluence_score", 0))
                is_alpha_sol = "SOL" in sym
                is_secondary_major = any(m in sym for m in ("BTC", "ETH", "BNB"))
                required_hurdle = secondary_min_score if is_secondary_major else sol_min_score
                if score_abs >= required_hurdle:
                    actionable_eligible.append(item)
                    if is_alpha_sol and sol_actionable is None:
                        sol_actionable = item

            # Alpha Tier Selection (BR-024):
            # In legacy watchlist mode (or when SOL beats/ties altcoins over BTC/ETH), SOL takes priority over BTC/ETH.
            if sol_actionable and (not use_dynamic_funnel or not actionable_eligible or abs(sol_actionable.get("confluence_score", 0)) >= abs(actionable_eligible[0].get("confluence_score", 0))):
                best_setup = sol_actionable
            elif actionable_eligible:
                actionable_eligible.sort(key=lambda x: abs(x.get("confluence_score", 0)), reverse=True)
                best_setup = actionable_eligible[0]
            else:
                best_setup = eligible_items[0] if eligible_items else (sorted_items[0] if sorted_items else None)

            self.last_scan_time = time.time()
            self.latest_report = {
                "timestamp": self.last_scan_time,
                "session": session_info,
                "current_equity": round(current_equity, 2),
                "btc_min_equity_threshold": self.btc_min_equity,
                "actionable_setup_found": len(actionable_eligible) > 0,
                "total_screened": len(sorted_items),
                "total_universe_count": total_universe_count,
                "capital_eligible_count": capital_eligible_count,
                "deep_screened_count": len(sorted_items),
                "top_k_symbols": target_symbols,
                "items": sorted_items,
                "best_setup": best_setup
            }
            logger.info(
                f"Market screening completed for {len(sorted_items)} pairs (Universe: {total_universe_count}, "
                f"Eligible: {capital_eligible_count}, Equity: ${current_equity:.2f}). "
                f"Best setup: {best_setup.get('symbol') if best_setup else 'None'} "
                f"(Score: {best_setup.get('confluence_score') if best_setup else 'N/A'}, "
                f"Eligible: {best_setup.get('capital_eligible') if best_setup else 'N/A'})"
            )
            return self.latest_report
        finally:
            self.is_scanning = False

    def _calculate_ema(self, values: List[float], period: int) -> float:
        return calculate_ema(values, period)

    def _calculate_rsi(self, values: List[float], period: int = 14) -> float:
        return calculate_rsi(values, period)

    def _calculate_atr(self, highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> float:
        return calculate_atr(highs, lows, closes, period, fallback_default=10.0)

    def _detect_fvg_directional(self, highs: List[float], lows: List[float]) -> Dict[str, bool]:
        return detect_fvg_directional(highs, lows)

    def _detect_fvg(self, highs: List[float], lows: List[float]) -> bool:
        return detect_fvg_directional(highs, lows)["fvg_detected"]

    def _detect_order_block_directional(
        self,
        closes: List[float],
        highs: List[float],
        lows: List[float],
        volumes: List[float]
    ) -> Dict[str, bool]:
        return detect_order_block_directional(closes, highs, lows, volumes)

    def _detect_order_block(
        self,
        closes: List[float],
        highs: List[float],
        lows: List[float],
        volumes: List[float]
    ) -> bool:
        return detect_order_block_directional(closes, highs, lows, volumes)["order_block_detected"]
