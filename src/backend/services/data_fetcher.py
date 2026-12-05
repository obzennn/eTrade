import asyncio
import json
import logging
import math
import os
import time
from typing import Dict, Any, List, Optional
import aiohttp

from src.backend.services.binance_client import BinanceFuturesClient
from src.backend.core.events import EventBus
from src.backend.utils.indicators import (
    calculate_atr,
    calculate_ema,
    calculate_rsi,
    detect_fvg_directional,
    detect_order_block_directional,
)

logger = logging.getLogger("DataFetcher")


class DataFetcher:
    """
    High-Performance Real-Time Market Data Streamer utilizing native Binance Futures WebSockets.
    Maintains in-memory rolling candle buffer (zero polling, zero REST rate limits) and emits kline updates.
    Supports Stage 1 (!ticker@arr all-market radar) + Stage 2 (Top-K @kline_15m and @bookTicker) multiplexing.
    """

    def __init__(
        self,
        binance_client: BinanceFuturesClient,
        event_bus: EventBus,
        symbol: str = "BTCUSDT",
        interval: str = "15m",
        poll_interval: float = 3.0,
        watchlist: Optional[List[str]] = None,
        watchlist_mode: Optional[str] = None
    ):
        self.client = binance_client
        self.event_bus = event_bus
        self.symbol = symbol.upper()
        self.interval = interval
        self.poll_interval = poll_interval
        self.watchlist_mode = (watchlist_mode or os.getenv("WATCHLIST_MODE", "ALL")).upper()
        self.watchlist = [s.upper() for s in (watchlist or [self.symbol])]
        if self.symbol not in self.watchlist:
            self.watchlist.insert(0, self.symbol)
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._session: Optional[aiohttp.ClientSession] = None

        # Rolling candle buffer: up to 250 recent candles (maintains full 200-candle history for true EMA 200)
        self.klines_buffer: List[Dict[str, Any]] = []
        # Multi-symbol candle buffers for watchlist (TR-034.1)
        self.candle_buffers: Dict[str, List[Dict[str, Any]]] = {s: [] for s in self.watchlist}
        # All-market 24h mini-ticker cache populated by !ticker@arr WebSocket stream (Stage 1 Funnel)
        self.market_tickers: Dict[str, Dict[str, Any]] = {}
        # Real-time top-of-book bid/ask/OBI cache populated by @bookTicker WebSocket stream (Stage 2 Funnel)
        self.book_tickers: Dict[str, Dict[str, float]] = {}
        self.last_emit_time: float = 0.0
        self.last_funding_rate: float = 0.0001
        self.last_funding_time: float = 0.0
        self._latest_price_override: float = 0.0
        self._last_watchlist_reconnect: float = 0.0

    def get_candle_buffer(self, symbol: str) -> List[Dict[str, Any]]:
        """Returns in-memory rolling candle buffer for requested symbol (TR-034.1)."""
        sym = symbol.upper()
        if sym == self.symbol and self.klines_buffer:
            return list(self.klines_buffer)
        buf = self.candle_buffers.get(sym, [])
        return list(buf)

    @property
    def latest_price(self) -> float:
        """Returns the latest close price from the in-memory candle buffer, or 0.0 if empty."""
        if self.klines_buffer and isinstance(self.klines_buffer[-1], dict):
            return float(self.klines_buffer[-1].get("c") or 0.0)
        return float(self._latest_price_override or 0.0)

    @latest_price.setter
    def latest_price(self, value: float):
        self._latest_price_override = float(value or 0.0)

    def start(self):
        """Starts real-time WebSocket market data stream."""
        if not self._running:
            self._running = True
            self._task = asyncio.create_task(self._stream_loop())
            logger.info(f"DataFetcher WebSocket streaming started for {self.symbol} ({self.interval}).")

    async def stop(self):
        """Gracefully disconnects WebSocket stream."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._session and not self._session.closed:
            await self._session.close()
        logger.info("DataFetcher WebSocket stream stopped.")

    async def switch_symbol(self, new_symbol: str):
        """Dynamically switches the active WebSocket streaming symbol without restarting bot."""
        new_symbol = new_symbol.upper()
        if self.symbol == new_symbol:
            return

        logger.info(f"🔄 [DataFetcher] Switching active WebSocket kline stream: {self.symbol} -> {new_symbol}")
        self.symbol = new_symbol
        # Restore buffer from multi-symbol candle store if available
        if new_symbol in self.candle_buffers and self.candle_buffers[new_symbol]:
            self.klines_buffer = list(self.candle_buffers[new_symbol])
        else:
            self.klines_buffer = []
        self.last_funding_time = 0.0

        if new_symbol not in self.watchlist:
            self.watchlist.append(new_symbol)
            self.candle_buffers.setdefault(new_symbol, [])
            # Reconnect stream if new symbol was not already in combined stream
            if self._task and not self._task.done():
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass

            if self._session and not self._session.closed:
                await self._session.close()
                self._session = None

            if self._running:
                self._task = asyncio.create_task(self._stream_loop())
                logger.info(f"🔄 [DataFetcher] Resubscribed to combined WebSocket stream with {new_symbol}.")

    def _get_ws_url(self) -> str:
        """Constructs multiplexed Binance Futures WebSocket URL (!ticker@arr + Top-K @kline_15m + @bookTicker)."""
        is_testnet = getattr(self.client, "testnet", True) is True
        if self.watchlist_mode == "ALL" or len(self.watchlist) > 1:
            base_ws = "wss://stream.binancefuture.com/stream?streams=" if is_testnet else "wss://fstream.binance.com/stream?streams="
            streams: List[str] = []
            if self.watchlist_mode == "ALL":
                streams.append("!ticker@arr")
            for s in self.watchlist:
                s_low = s.lower()
                streams.append(f"{s_low}@kline_{self.interval}")
                if self.watchlist_mode == "ALL":
                    streams.append(f"{s_low}@bookTicker")
            return f"{base_ws}{'/'.join(streams)}"
        base_ws = "wss://stream.binancefuture.com/ws" if is_testnet else "wss://fstream.binance.com/ws"
        return f"{base_ws}/{self.symbol.lower()}@kline_{self.interval}"

    async def update_watchlist(self, new_symbols: List[str]):
        """Updates the Top-K hot watchlist for Stage 2 multiplexed streaming while preserving active symbol."""
        cleaned = []
        for s in [self.symbol] + list(new_symbols or []):
            s_up = s.strip().upper()
            if s_up and s_up not in cleaned:
                cleaned.append(s_up)
                self.candle_buffers.setdefault(s_up, [])
        if set(cleaned) == set(self.watchlist) and len(cleaned) == len(self.watchlist):
            return
        self.watchlist = cleaned

        # Restart multiplexed WS stream cleanly when Top-K symbols change (throttled to avoid reconnect churn)
        now = time.time()
        if self._running and (now - self._last_watchlist_reconnect >= 60.0):
            self._last_watchlist_reconnect = now
            if self._task and not self._task.done():
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            if self._session and not self._session.closed:
                await self._session.close()
                self._session = None
            self._task = asyncio.create_task(self._stream_loop())
            logger.info(f"[DataFetcher] Multiplexed WS resubscribed to Top-{len(self.watchlist)} symbols.")

    def get_symbol_price(self, symbol: str) -> float:
        """Returns latest known price for any symbol from candle_buffers or !ticker@arr market_tickers."""
        sym = (symbol or "").upper()
        if sym == self.symbol and self.latest_price > 0:
            return self.latest_price
        buf = self.candle_buffers.get(sym)
        if buf and isinstance(buf[-1], dict):
            c_val = float(buf[-1].get("c") or 0.0)
            if c_val > 0:
                return c_val
        ticker = self.market_tickers.get(sym)
        if ticker and isinstance(ticker, dict):
            return float(ticker.get("price") or 0.0)
        return 0.0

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

    async def _stream_loop(self):
        """Continuous resilient WebSocket connection loop with exponential reconnect backoff."""
        # 1. Attempt initial klines seed from REST (if available and not banned)
        await self._seed_klines()

        backoff = 2.0
        while self._running:
            stream_url = self._get_ws_url()
            try:
                if self._session is None or self._session.closed:
                    self._session = aiohttp.ClientSession()

                logger.info(f"Connecting to Binance Futures WebSocket: {stream_url}...")
                async with self._session.ws_connect(
                    stream_url,
                    timeout=15,
                    heartbeat=20.0,
                    receive_timeout=60.0,
                ) as ws:
                    logger.info(f"Connected to Binance Futures WebSocket stream for {self.symbol} (Watchlist: {self.watchlist})!")
                    backoff = 2.0  # Reset backoff on successful connect

                    async for msg in ws:
                        if not self._running:
                            break
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            await self._handle_ws_message(msg.data)
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            logger.warning(f"Binance WebSocket stream closed/error: {msg}")
                            break
                if self._running:
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 1.5, 30.0)
            except asyncio.CancelledError:
                break
            except Exception as e:
                err_msg = str(e)
                if "getaddrinfo failed" in err_msg or "Cannot connect to host" in err_msg:
                    logger.warning(f"Binance WebSocket: DNS/network currently unreachable ({self.symbol}). Retrying in {backoff:.1f}s...")
                else:
                    logger.warning(f"Binance WebSocket error: {e}. Reconnecting in {backoff:.1f}s...")
                if self._session and not self._session.closed:
                    await self._session.close()
                    self._session = None
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 30.0)

    async def _handle_ws_message(self, raw_data: str):
        """
        Processes real-time messages from Binance WebSocket:
        1. !ticker@arr all-market 24h mini-ticker array (Stage 1 Radar)
        2. <symbol>@bookTicker real-time top-of-book bid/ask/imbalance (Stage 2 Microstructure)
        3. <symbol>@kline_<interval> rolling 200-candle history (Stage 2 SMC & Technicals)
        """
        try:
            payload = json.loads(raw_data)

            # 1. All-Market 24hr Ticker Array (!ticker@arr)
            if isinstance(payload, list) or (isinstance(payload, dict) and isinstance(payload.get("data"), list)):
                ticker_list = payload if isinstance(payload, list) else payload["data"]
                now_ts = time.time()
                for item in ticker_list:
                    if not isinstance(item, dict):
                        continue
                    t_sym = str(item.get("s") or "").upper()
                    if not t_sym.endswith("USDT"):
                        continue
                    last_p = float(item.get("c") or 0.0)
                    if last_p <= 0:
                        continue
                    self.market_tickers[t_sym] = {
                        "symbol": t_sym,
                        "price": last_p,
                        "open_24h": float(item.get("o") or last_p),
                        "high_24h": float(item.get("h") or last_p),
                        "low_24h": float(item.get("l") or last_p),
                        "change_24h_pct": float(item.get("P") or 0.0),
                        "quote_volume_24h": float(item.get("q") or 0.0),
                        "base_volume_24h": float(item.get("v") or 0.0),
                        "timestamp": now_ts,
                    }
                return

            if not isinstance(payload, dict):
                return

            # Detect combined stream format: {"stream": "...", "data": {...}}
            stream_name = str(payload.get("stream") or "").lower()
            if "data" in payload and isinstance(payload["data"], dict):
                inner_data = payload["data"]
            else:
                inner_data = payload

            # 2. BookTicker message (<symbol>@bookTicker)
            if ("bookticker" in stream_name or inner_data.get("e") == "bookTicker") or (
                "k" not in inner_data and "b" in inner_data and "a" in inner_data
            ):
                b_sym = str(inner_data.get("s") or self.symbol).upper()
                best_bid = float(inner_data.get("b") or 0.0)
                bid_qty = float(inner_data.get("B") or 0.0)
                best_ask = float(inner_data.get("a") or 0.0)
                ask_qty = float(inner_data.get("A") or 0.0)
                if best_bid > 0 and best_ask > 0:
                    mid = (best_bid + best_ask) / 2.0
                    spread = max(0.0, best_ask - best_bid)
                    spread_bps = round((spread / mid) * 10000.0, 2) if mid > 0 else 0.0
                    tot_q = bid_qty + ask_qty
                    obi = round((bid_qty - ask_qty) / tot_q, 4) if tot_q > 0 else 0.0
                    self.book_tickers[b_sym] = {
                        "best_bid": best_bid,
                        "best_ask": best_ask,
                        "bid_qty": bid_qty,
                        "ask_qty": ask_qty,
                        "spread": spread,
                        "spread_bps": spread_bps,
                        "order_book_imbalance": obi,
                    }
                return

            # 3. Kline message (<symbol>@kline_<interval>)
            k = inner_data.get("k", {})
            sym = (inner_data.get("s") or k.get("s") or self.symbol).upper()

            if not k:
                return

            open_time = int(k.get("t", 0))
            close_time = int(k.get("T", 0))
            open_p = float(k.get("o", 0.0))
            high_p = float(k.get("h", 0.0))
            low_p = float(k.get("l", 0.0))
            close_p = float(k.get("c", 0.0))
            vol = float(k.get("v", 0.0))
            is_closed = bool(k.get("x", False))

            candle_entry = {
                "t": open_time,
                "T": close_time,
                "o": open_p,
                "h": high_p,
                "l": low_p,
                "c": close_p,
                "v": vol,
                "x": is_closed
            }

            if close_p > 0:
                ticker_entry = self.market_tickers.setdefault(sym, {"symbol": sym})
                ticker_entry["price"] = close_p
                ticker_entry["timestamp"] = time.time()

            # Update rolling in-memory buffer for symbol in candle_buffers
            sym_buf = self.candle_buffers.setdefault(sym, [])
            if sym_buf and sym_buf[-1]["t"] == open_time:
                sym_buf[-1] = candle_entry
            else:
                sym_buf.append(candle_entry)
                if len(sym_buf) > 250:
                    sym_buf.pop(0)

            # If symbol is the active trading symbol, update primary klines_buffer and trigger events
            if sym == self.symbol:
                if self.klines_buffer and self.klines_buffer[-1]["t"] == open_time:
                    self.klines_buffer[-1] = candle_entry
                else:
                    self.klines_buffer.append(candle_entry)
                    if len(self.klines_buffer) > 250:
                        self.klines_buffer.pop(0)

                # Ensure minimum buffer length before feature calculation
                if len(self.klines_buffer) < 20:
                    self._expand_buffer_synthetic(candle_entry)

                now = time.time()
                # Throttled funding rate fetch (only if client is not banned - TR-034.3)
                if (now - self.last_funding_time >= 300.0) and hasattr(self.client, "get_funding_rate"):
                    if not (hasattr(self.client, "is_banned") and self.client.is_banned()):
                        try:
                            self.last_funding_rate = await self.client.get_funding_rate(self.symbol)
                            self.last_funding_time = now
                        except Exception:
                            pass

                if is_closed or (now - self.last_emit_time >= 2.0):
                    self.last_emit_time = now
                    features = self._calculate_features_from_buffer(candle_entry)
                    if features:
                        features["funding_rate"] = self.last_funding_rate
                        await self.event_bus.emit("kline_update", features)
        except Exception as e:
            logger.error(f"Error handling WebSocket message: {e}")

    async def _seed_klines(self):
        """Attempts to pre-populate kline buffer via REST sequentially with pacing, or uses cached baseline if banned (TR-034.3)."""
        if hasattr(self.client, "is_banned") and self.client.is_banned():
            logger.info("REST client rate-limited; seeding kline buffer progressively via WebSocket stream.")
            return

        symbols_to_seed = list(self.watchlist)
        for sym in symbols_to_seed:
            if hasattr(self.client, "is_banned") and self.client.is_banned():
                break
            try:
                klines = await self.client.get_klines(sym, self.interval, limit=200)
                if klines and len(klines) >= 10:
                    parsed_candles = [
                        {
                            "t": int(k[0]),
                            "o": float(k[1]),
                            "h": float(k[2]),
                            "l": float(k[3]),
                            "c": float(k[4]),
                            "v": float(k[5]),
                            "T": int(k[6]),
                            "x": True
                        }
                        for k in klines
                    ]
                    self.candle_buffers[sym] = parsed_candles
                    if sym == self.symbol:
                        self.klines_buffer = list(parsed_candles)
                    logger.info(f"Seeded {len(parsed_candles)} historical klines via REST for {sym}.")
                # Pace seeding between symbols to eliminate burst rate limits
                await asyncio.sleep(0.3)
            except Exception as e:
                logger.warning(f"Could not seed klines via REST for {sym} ({e}). Will stream via WebSocket.")

    def _expand_buffer_synthetic(self, base_candle: Dict[str, Any]):
        """Synthesizes baseline candles around current price if starting with empty buffer."""
        c = base_candle["c"]
        v = base_candle["v"] or 100.0
        t = base_candle["t"]
        step = 15 * 60 * 1000
        while len(self.klines_buffer) < 30:
            idx = len(self.klines_buffer)
            mock_t = t - (30 - idx) * step
            self.klines_buffer.insert(0, {
                "t": mock_t,
                "o": c * 0.999,
                "h": c * 1.002,
                "l": c * 0.998,
                "c": c,
                "v": v,
                "T": mock_t + step - 1,
                "x": True
            })

    def _calculate_features_from_buffer(self, current_candle: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Calculates quantitative features, microstructure bookTicker data, and directional SMC flags from rolling buffer."""
        if not self.klines_buffer or len(self.klines_buffer) < 10:
            return None

        closes = [float(k["c"]) for k in self.klines_buffer]
        highs = [float(k["h"]) for k in self.klines_buffer]
        lows = [float(k["l"]) for k in self.klines_buffer]
        volumes = [float(k["v"]) for k in self.klines_buffer]

        current_price = float(current_candle["c"])
        ema_200 = self._calculate_ema(closes, 200)
        rsi = self._calculate_rsi(closes, 14)
        atr = self._calculate_atr(highs, lows, closes, 14)

        vol_sma = sum(volumes[-20:]) / min(len(volumes), 20)
        cur_volume = float(current_candle["v"])

        candles_24h = 96 if self.interval == "15m" else (24 if self.interval == "1h" else 96)
        p_24h_idx = max(0, len(closes) - candles_24h)
        p_start = closes[p_24h_idx]
        price_24h_change_pct = ((current_price - p_start) / p_start) * 100 if p_start > 0 else 0.0
        ticker_info = self.market_tickers.get(self.symbol)
        if ticker_info and "change_24h_pct" in ticker_info and len(closes) < candles_24h:
            price_24h_change_pct = float(ticker_info["change_24h_pct"])

        fvg_info = self._detect_fvg_directional(highs, lows)
        ob_info = self._detect_order_block_directional(closes, highs, lows, volumes)

        book = self.book_tickers.get(self.symbol)
        if book and book.get("best_bid", 0.0) > 0 and book.get("best_ask", 0.0) > 0:
            best_bid = float(book["best_bid"])
            best_ask = float(book["best_ask"])
            order_book_imbalance = float(book.get("order_book_imbalance", 0.0))
            spread_val = max(0.0, best_ask - best_bid)
            spread_bps = float(book.get("spread_bps", 0.0))
        else:
            best_bid = current_price * 0.9999
            best_ask = current_price * 1.0001
            order_book_imbalance = 0.0
            spread_val = max(0.0, best_ask - best_bid)
            spread_bps = round((spread_val / current_price) * 10000.0, 2) if current_price > 0 else 2.0

        return {
            "symbol": self.symbol,
            "price": current_price,
            "candle_open_time": current_candle["t"],
            "candle_close_time": current_candle["T"],
            "is_closed": bool(current_candle.get("x", False)),
            "ema_200": self._round_dynamic(self.symbol, ema_200, reference_price=current_price),
            "rsi": round(rsi, 2),
            "atr": self._round_dynamic(self.symbol, atr, reference_price=current_price, extra_decimals=1),
            "volume": cur_volume,
            "vol_sma": round(vol_sma, 2),
            "price_24h_change_pct": round(price_24h_change_pct, 2),
            "funding_rate": self.last_funding_rate,
            "best_bid": self._round_dynamic(self.symbol, best_bid, reference_price=current_price),
            "best_ask": self._round_dynamic(self.symbol, best_ask, reference_price=current_price),
            "order_book_imbalance": order_book_imbalance,
            "spread": self._round_dynamic(self.symbol, spread_val, reference_price=current_price, extra_decimals=2),
            "spread_bps": spread_bps,
            "fvg_detected": fvg_info["fvg_detected"],
            "bullish_fvg": fvg_info["bullish_fvg"],
            "bearish_fvg": fvg_info["bearish_fvg"],
            "order_block_detected": ob_info["order_block_detected"],
            "bullish_ob": ob_info["bullish_ob"],
            "bearish_ob": ob_info["bearish_ob"],
        }

    async def get_latest_features(self) -> Optional[Dict[str, Any]]:
        """Synchronous or on-demand feature retrieval from current buffer."""
        if not self.klines_buffer:
            await self._seed_klines()
        if not self.klines_buffer:
            return None
        return self._calculate_features_from_buffer(self.klines_buffer[-1])

    def _calculate_ema(self, values: List[float], period: int) -> float:
        return calculate_ema(values, period)

    def _calculate_rsi(self, values: List[float], period: int = 14) -> float:
        return calculate_rsi(values, period)

    def _calculate_atr(self, highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> float:
        return calculate_atr(highs, lows, closes, period, fallback_default=100.0)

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
