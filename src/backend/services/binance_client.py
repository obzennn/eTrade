import aiohttp
import asyncio
from dataclasses import dataclass
from decimal import ROUND_HALF_UP
import hashlib
import hmac
import time
import urllib.parse
import logging
from typing import Dict, Any, List, Optional, Tuple

from src.backend.utils.precision import (
    fallback_price_decimals,
    quantize_qty_to_step,
    quantize_to_tick,
    step_to_precision,
)

logger = logging.getLogger("BinanceClient")


@dataclass
class SymbolSpec:
    """Exchange metadata specification for a perpetual futures contract (Stage 0 SymbolRegistry)."""
    symbol: str
    tick_size: float = 0.01
    price_precision: int = -1
    step_size: float = 0.01
    min_qty: float = 0.01
    qty_precision: int = -1
    min_notional: float = 5.0
    onboard_date: int = 0

    def __post_init__(self):
        self.symbol = self.symbol.upper()
        if self.price_precision < 0:
            self.price_precision = step_to_precision(self.tick_size)
        if self.qty_precision < 0:
            self.qty_precision = step_to_precision(self.step_size)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)



class BinanceFuturesClient:
    """Asynchronous Binance Futures USDⓈ-M REST API client with testnet & live support."""

    def __init__(
        self,
        api_key: str = "",
        api_secret: str = "",
        testnet: bool = True,
        event_bus: Optional[Any] = None
    ):
        if not api_key or "your_" in api_key.lower():
            self.api_key = ""
            self.api_secret = ""
        else:
            self.api_key = api_key
            self.api_secret = api_secret
        self.testnet = testnet
        self.event_bus = event_bus
        self.base_url = "https://testnet.binancefuture.com" if testnet else "https://fapi.binance.com"
        self.session: Optional[aiohttp.ClientSession] = None
        self.time_offset: int = 0
        self.time_synced: bool = False
        self.banned_until: float = 0.0
        self.last_known_balance: float = 0.0
        self.last_known_equity: float = 0.0
        self.last_known_wallet: float = 0.0
        self._funding_rate_cache: Dict[str, Dict[str, Any]] = {}
        self._all_funding_sync_time: float = 0.0
        self.symbol_specs: Dict[str, SymbolSpec] = {}
        self._exchange_info_time: float = 0.0
        self._exchange_info_ttl: float = 21600.0
        self._positions_cache: Optional[List[Dict[str, Any]]] = None
        self._positions_cache_time: float = 0.0
        self._positions_cache_ttl: float = 30.0
        self._account_summary_cache: Optional[Dict[str, float]] = None
        self._account_summary_cache_time: float = 0.0
        self._account_summary_cache_ttl: float = 15.0
        self._last_request_time: float = 0.0
        self._min_request_interval: float = 0.20
        self._pacer_lock: Optional[asyncio.Lock] = None
        self._pacer_loop: Optional[asyncio.AbstractEventLoop] = None
        self._last_ban_warn_time: float = 0.0
        self._last_probe_time: float = 0.0

    def is_banned(self) -> bool:
        """Returns True if the IP is currently in a Binance rate-limit cooldown (HTTP 418/429)."""
        return time.time() < self.banned_until

    def invalidate_positions_cache(self):
        """Invalidates in-memory positions and account summary caches (e.g. after order placement or trade execution)."""
        self._positions_cache = None
        self._positions_cache_time = 0.0
        self._account_summary_cache = None
        self._account_summary_cache_time = 0.0

    async def _pace_outbound_request(self) -> None:
        """Enforces loop-safe minimum inter-request interval (TR-032.1) to prevent outbound rate bursts."""
        cur_loop = asyncio.get_running_loop()
        if self._pacer_lock is None or self._pacer_loop is not cur_loop:
            self._pacer_lock = asyncio.Lock()
            self._pacer_loop = cur_loop

        async with self._pacer_lock:
            if self._min_request_interval > 0 and self._last_request_time > 0:
                elapsed = time.monotonic() - self._last_request_time
                if 0 <= elapsed < self._min_request_interval:
                    await asyncio.sleep(self._min_request_interval - elapsed)
            self._last_request_time = time.monotonic()

    async def probe_circuit_breaker(self) -> bool:
        """
        Lightweight non-destructive probe to check if Binance rate-limit ban has expired early.
        Tests signed positionRisk (or public klines) to accurately check if exchange is accepting requests.
        """
        try:
            session = await self._get_session()
            if self.api_key and self.api_secret:
                params = {"timestamp": int(time.time() * 1000) + self.time_offset, "recvWindow": 60000}
                query = "&".join(f"{k}={v}" for k, v in params.items())
                sig = self._generate_signature(params)
                url = f"{self.base_url}/fapi/v2/positionRisk?{query}&signature={sig}"
                headers = {"X-MBX-APIKEY": self.api_key}
            else:
                url = f"{self.base_url}/fapi/v1/klines?symbol=BTCUSDT&interval=15m&limit=1"
                headers = {}

            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status == 200:
                    self.banned_until = 0.0
                    self.invalidate_positions_cache()
                    logger.info("✅ [CircuitBreaker] Health probe succeeded: Binance rate-limit ban is cleared.")
                    return True
                elif resp.status in (418, 429):
                    try:
                        data = await resp.json()
                        msg = str(data.get("msg", ""))
                    except Exception:
                        msg = f"HTTP {resp.status}"
                    import re
                    match = re.search(r"banned until (\d+)", msg)
                    if match:
                        ban_ts_sec = int(match.group(1)) / 1000.0
                        if ban_ts_sec > time.time():
                            self.banned_until = ban_ts_sec
                    logger.debug(f"[CircuitBreaker] Probe confirmed ban still active: {msg}")
                    return False
        except Exception as e:
            logger.debug(f"[CircuitBreaker] Probe exception: {e}")
        return False

    def reset_circuit_breaker(self):
        """Manually and unconditionally resets the rate-limit circuit breaker."""
        self.banned_until = 0.0
        self.invalidate_positions_cache()
        logger.info("🔓 [CircuitBreaker] Rate-limit circuit breaker manually reset.")

    def get_symbol_spec(self, symbol: str) -> Optional[SymbolSpec]:
        """Returns cached SymbolSpec for a perpetual contract if exchangeInfo has been hydrated."""
        if not symbol:
            return None
        return self.symbol_specs.get(symbol.upper())

    def evaluate_capital_eligibility(
        self,
        symbol: str,
        mark_price: float,
        current_equity: float,
        max_leverage: int = 5,
        min_sl_pct: float = 0.015
    ) -> Tuple[bool, str, float]:
        """
        Evaluates whether a perpetual contract is tradeable for a given account equity (e.g. $10.00 micro-capital).
        Returns (eligible: bool, reason: str, effective_min_notional: float).
        """
        s = (symbol or "").upper()
        spec = self.get_symbol_spec(s)
        safe_price = float(mark_price or 0.0)
        if spec is not None:
            min_notional = float(spec.min_notional or 5.0)
            min_qty = max(float(spec.min_qty or 0.0), float(spec.step_size or 0.0))
        else:
            if "BTC" in s:
                min_notional, min_qty = 100.0, 0.001
            elif "ETH" in s:
                min_notional, min_qty = 20.0, 0.01
            elif "SOL" in s:
                min_notional, min_qty = 5.0, 0.1
            elif "BNB" in s:
                min_notional, min_qty = 5.0, 0.01
            elif any(c in s for c in ["DOGE", "ADA", "TRX", "GALA", "PEPE", "SHIB", "BONK", "FLOKI", "NOT"]):
                min_notional, min_qty = 5.0, 1.0
            else:
                min_notional = 5.0
                min_qty = 1.0 if (0 < safe_price < 1.0) else (0.1 if (0 < safe_price < 50.0) else 0.01)

        lot_notional = (min_qty * safe_price) if safe_price > 0 else 0.0
        effective_min_notional = round(max(min_notional, lot_notional), 2)

        # If BTC and legacy $300 threshold applies on non-spec fallback or large BTC lot
        if "BTC" in s and current_equity < 300.0:
            return (
                False,
                f"Equity (${current_equity:.2f}) is below $300 minimum threshold. Locked to preserve 1.5% risk rule on 0.001 BTC lot size.",
                effective_min_notional
            )

        max_lev = max(1, int(max_leverage or 5))
        max_notional_by_margin = current_equity * 0.60 * max_lev
        sl_floor = max(float(min_sl_pct or 0.015), 0.015)
        max_micro_risk_usdt = current_equity * 0.030  # Max 3.0% equity risk on minimum order size
        min_order_risk_usdt = (effective_min_notional * 1.10) * sl_floor

        if current_equity <= 0 or (effective_min_notional * 1.10) > max_notional_by_margin or min_order_risk_usdt > max_micro_risk_usdt:
            req_eq_margin = (effective_min_notional * 1.10) / (0.60 * max_lev)
            req_eq_risk = min_order_risk_usdt / 0.030
            req_eq = round(max(req_eq_margin, req_eq_risk), 2)
            return (
                False,
                f"Min notional ${effective_min_notional:.2f} exceeds ${current_equity:.2f} equity capacity (requires >= ${req_eq:.2f} equity).",
                effective_min_notional
            )

        return (True, "", effective_min_notional)

    def round_price(self, symbol: str, price: float) -> float:
        """
        Formats price according to Binance Futures USD-M tick size (Decimal quantization against SymbolSpec,
        falling back cleanly to deterministic price brackets when symbol_specs is empty).
        """
        s = (symbol or "").upper()
        p = float(price or 0.0)
        if p <= 0:
            return 0.0

        spec = self.symbol_specs.get(s)
        if spec is not None and spec.tick_size > 0:
            try:
                return quantize_to_tick(p, spec.tick_size, rounding=ROUND_HALF_UP)
            except Exception:
                return round(p, spec.price_precision)

        if "BTC" in s:
            return round(p, 1)
        if any(coin in s for coin in ["PEPE", "SHIB", "BONK", "FLOKI", "BOME", "MEME", "NOT", "LUNC", "XEC"]) and p < 0.1:
            return round(p, 7 if p < 0.001 else 6)
        if any(coin in s for coin in ["XRP", "DOGE", "ADA", "TRX", "GALA", "MATIC"]):
            return round(p, 4)
        return round(p, fallback_price_decimals(p, min_decimals=2))

    def round_quantity(self, symbol: str, qty: float) -> float:
        """
        Formats quantity according to Binance Futures LOT_SIZE stepSize and minQty (Decimal quantization
        against SymbolSpec, falling back cleanly to deterministic rules when symbol_specs is empty).
        """
        s = (symbol or "").upper()
        q = float(qty or 0.0)

        spec = self.symbol_specs.get(s)
        if spec is not None and spec.step_size > 0:
            try:
                return quantize_qty_to_step(
                    q,
                    spec.step_size,
                    rounding=ROUND_HALF_UP,
                    min_qty=spec.min_qty,
                    qty_precision=spec.qty_precision,
                )
            except Exception:
                return float(int(round(max(q, spec.min_qty)))) if spec.qty_precision == 0 else round(max(q, spec.min_qty), spec.qty_precision)

        if "BTC" in s:
            return round(max(q, 0.001), 3)
        if "ETH" in s:
            return round(max(q, 0.01), 3)
        if "SOL" in s:
            return round(max(q, 0.1), 1)
        if "BNB" in s:
            return round(max(q, 0.01), 2)
        if "XRP" in s:
            return round(max(q, 0.1), 1)
        if any(coin in s for coin in ["DOGE", "ADA", "TRX", "GALA", "PEPE", "SHIB", "BONK", "FLOKI", "NOT"]):
            return float(int(round(max(q, 1.0))))
        return round(q, 2)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10, connect=3)
            )
        return self.session

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()

    async def sync_server_time(self, max_retries: int = 2) -> int:
        """Synchronizes local clock with Binance Futures server time to prevent error -1021."""
        if self.is_banned():
            return 0
        for attempt in range(max_retries):
            try:
                session = await self._get_session()
                url = f"{self.base_url}/fapi/v1/time"
                t_before = int(time.time() * 1000)
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=5.0)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        t_after = int(time.time() * 1000)
                        rtt = (t_after - t_before) // 2
                        server_time = data["serverTime"]
                        self.time_offset = server_time - (t_after - rtt)
                        self.time_synced = True
                        logger.info(f"Synchronized with Binance server time. Clock offset: {self.time_offset}ms")
                        return self.time_offset
                    if resp.status in (418, 429):
                        try:
                            err_data = await resp.json()
                        except Exception:
                            err_data = {"msg": await resp.text()}
                        await self._handle_rate_limit_if_needed(resp.status, resp.headers, err_data, "/fapi/v1/time")
            except Exception as e:
                if self.is_banned():
                    break
                if attempt < max_retries - 1:
                    await asyncio.sleep(0.5)
                    continue
                logger.warning(f"Failed to synchronize Binance server time: {e} (auto-recovery via -1021 remains active)")
        return self.time_offset

    async def _handle_rate_limit_if_needed(self, status: int, headers: Any, data: Any, endpoint: str) -> None:
        """Detects HTTP 418/429 or code -1003, activates circuit breaker, emits event, and raises."""
        if status not in (418, 429) and not (isinstance(data, dict) and data.get("code") == -1003):
            return
        msg = str(data.get("msg", "")) if isinstance(data, dict) else str(data)
        import re
        match = re.search(r"banned until (\d+)", msg)
        if match:
            self.banned_until = float(match.group(1)) / 1000.0
        elif status == 429:
            retry_after = headers.get("Retry-After") if headers else None
            cooldown = 60.0
            if retry_after is not None:
                try:
                    parsed_ra = float(str(retry_after).strip())
                    if parsed_ra > 0:
                        cooldown = parsed_ra
                except (TypeError, ValueError):
                    cooldown = 60.0
            self.banned_until = time.time() + cooldown
        else:
            self.banned_until = time.time() + 300.0
        ban_utc = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(self.banned_until))
        duration_mins = max(0.1, round((self.banned_until - time.time()) / 60, 1))
        logger.critical(
            f"Binance IP Rate-Limit Ban activated! Outbound REST calls paused until {ban_utc}."
        )
        if self.event_bus:
            try:
                await self.event_bus.emit("api_rate_limit", {
                    "provider": "Binance Futures API",
                    "status_code": status,
                    "endpoint": endpoint,
                    "cooldown": f"{duration_mins}m (until {ban_utc})",
                    "reason": f"IP Rate Limit exceeded: {msg}",
                    "fallback": "WebSocket streaming & local in-memory tick safeguards active"
                })
            except Exception as bus_err:
                logger.warning(f"Could not dispatch Binance api_rate_limit event: {bus_err}")
        raise Exception(f"Binance API Error ({status}): IP paused until {ban_utc}. Use WebSocket.")

    def _generate_signature(self, params: Dict[str, Any]) -> str:
        query_string = urllib.parse.urlencode(params)
        return hmac.new(
            self.api_secret.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()

    async def _request(
        self,
        method: str,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        signed: bool = False
    ) -> Any:
        if self.is_banned():
            remaining_secs = int(self.banned_until - time.time())
            ban_utc_str = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(self.banned_until))
            logger.warning(
                f"[RateLimit CircuitBreaker] Skipping outbound REST call to {endpoint}. "
                f"IP temporarily banned until {ban_utc_str} ({remaining_secs}s remaining). "
                f"Protecting rate limit to ensure ban naturally expires."
            )
            if endpoint == "/fapi/v1/klines":
                return []
            if endpoint == "/fapi/v1/depth":
                return {"bids": [], "asks": []}
            if endpoint == "/fapi/v1/premiumIndex":
                return []
            raise Exception(f"Binance REST rate-limit ban active until {ban_utc_str}. Please use WebSocket for market updates.")

        session = await self._get_session()
        params = params or {}
        headers = {"X-MBX-APIKEY": self.api_key} if self.api_key else {}

        if signed and not self.time_synced:
            await self.sync_server_time()

        await self._pace_outbound_request()

        if signed:
            params["timestamp"] = int(time.time() * 1000) + self.time_offset
            params["recvWindow"] = 60000
            params["signature"] = self._generate_signature(params)

        url = f"{self.base_url}{endpoint}"
        try:
            async with session.request(method, url, params=params, headers=headers) as resp:
                try:
                    data = await resp.json()
                except Exception:
                    raw_text = await resp.text()
                    data = {"msg": raw_text}

                status_code = resp.status
                if status_code != 200:
                    # Detect rate limit IP ban (HTTP 418 / 429 / code -1003)
                    await self._handle_rate_limit_if_needed(status_code, resp.headers, data, endpoint)

                    # If error -1021 (timestamp outside recvWindow), resync time and retry once
                    if isinstance(data, dict) and data.get("code") == -1021:
                        logger.warning("Timestamp outside recvWindow (-1021). Re-synchronizing server time and retrying...")
                        await self.sync_server_time()
                        if self.is_banned():
                            ban_utc_str = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(self.banned_until))
                            raise Exception(f"Binance REST rate-limit ban active until {ban_utc_str}. Please use WebSocket.")
                        if signed:
                            params["timestamp"] = int(time.time() * 1000) + self.time_offset
                            params.pop("signature", None)
                            params["signature"] = self._generate_signature(params)
                        await self._pace_outbound_request()
                        async with session.request(method, url, params=params, headers=headers) as retry_resp:
                            try:
                                retry_data = await retry_resp.json()
                            except Exception:
                                retry_text = await retry_resp.text()
                                retry_data = {"msg": retry_text}
                            if retry_resp.status == 200:
                                return retry_data
                            status_code = retry_resp.status
                            data = retry_data
                            await self._handle_rate_limit_if_needed(status_code, retry_resp.headers, data, endpoint)
                    
                    # If error -4046 on marginType ("No need to change margin type"), log as debug to avoid false-alarm alert
                    is_benign_margin_error = (
                        endpoint == "/fapi/v1/marginType" and
                        isinstance(data, dict) and
                        data.get("code") == -4046
                    )
                    if is_benign_margin_error:
                        logger.debug(f"Binance marginType is already configured (-4046): {data.get('msg')}")
                    else:
                        logger.error(f"Binance API error {status_code} on {endpoint}: {data}")
                    raise Exception(f"Binance API Error ({status_code}): {data.get('msg', data)}")
                return data
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            logger.error(f"Network error calling Binance {endpoint}: {e}")
            raise

    async def get_klines(self, symbol: str = "BTCUSDT", interval: str = "15m", limit: int = 100) -> List[List[Any]]:
        return await self._request("GET", "/fapi/v1/klines", {"symbol": symbol, "interval": interval, "limit": limit})

    async def get_ticker_price(self, symbol: str = "BTCUSDT") -> float:
        data = await self._request("GET", "/fapi/v1/ticker/price", {"symbol": symbol})
        return float(data["price"])

    async def get_order_book(self, symbol: str = "BTCUSDT", limit: int = 20) -> Dict[str, Any]:
        return await self._request("GET", "/fapi/v1/depth", {"symbol": symbol, "limit": limit})

    async def get_account_equity(self) -> float:
        """Returns total mark-to-market margin balance (Equity) including unrealized PnL."""
        if not self.api_key:
            return self.last_known_equity if self.last_known_equity > 0 else 1000.0
        if self.is_banned():
            return self.last_known_equity
        try:
            acc = await self._request("GET", "/fapi/v2/account", signed=True)
            if isinstance(acc, dict):
                eq = acc.get("totalMarginBalance")
                if eq is not None:
                    val = float(eq)
                    if val >= 0.0:
                        self.last_known_equity = val
                    return val
                # Fallback to wallet balance + unrealized when explicit fields exist
                if acc.get("totalWalletBalance") is not None:
                    wallet = float(acc.get("totalWalletBalance"))
                    upnl = float(acc.get("totalUnrealizedProfit") or 0.0)
                    val = wallet + upnl
                    if val >= 0.0:
                        self.last_known_equity = val
                    return val
            return self.last_known_equity
        except Exception as e:
            logger.warning(f"Error fetching account equity: {e}")
            return self.last_known_equity

    async def get_account_balance(self, raise_on_error: bool = False) -> float:
        """Returns available USDT balance (free margin) for opening new positions."""
        return await self.get_available_balance(raise_on_error=raise_on_error)

    async def get_available_balance(self, raise_on_error: bool = False) -> float:
        """Returns available USDT balance (free margin) for opening new positions."""
        if not self.api_key:
            return self.last_known_balance if self.last_known_balance > 0 else 1000.0
        if self.is_banned():
            if raise_on_error:
                raise RuntimeError("Binance REST client is currently rate-limit banned")
            return self.last_known_balance
        try:
            acc = await self._request("GET", "/fapi/v2/account", signed=True)
            if isinstance(acc, dict):
                avail = acc.get("availableBalance")
                if avail is not None:
                    val = float(avail)
                    if val >= 0.0:
                        self.last_known_balance = val
                        if val == 0.0:
                            self._account_summary_cache = None
                    return val
            # Fallback to /fapi/v2/balance
            data = await self._request("GET", "/fapi/v2/balance", signed=True)
            if isinstance(data, list):
                for asset in data:
                    if isinstance(asset, dict) and asset.get("asset") == "USDT":
                        raw_avail = asset.get("availableBalance")
                        if raw_avail is None:
                            raw_avail = asset.get("balance")
                        if raw_avail is not None:
                            val = float(raw_avail)
                            if val >= 0.0:
                                self.last_known_balance = val
                                if val == 0.0:
                                    self._account_summary_cache = None
                            return val
            if raise_on_error:
                raise RuntimeError("Available USDT balance missing from Binance response")
            return self.last_known_balance
        except Exception as e:
            logger.warning(f"Error fetching available balance: {e}")
            if raise_on_error:
                raise
            return self.last_known_balance

    async def get_wallet_balance(self) -> float:
        """Returns unleveraged cash wallet balance (without unrealized PnL)."""
        if not self.api_key:
            return self.last_known_wallet if self.last_known_wallet > 0 else 1000.0
        if self.is_banned():
            return self.last_known_wallet
        try:
            acc = await self._request("GET", "/fapi/v2/account", signed=True)
            if isinstance(acc, dict):
                wallet = acc.get("totalWalletBalance")
                if wallet is not None:
                    val = float(wallet)
                    if val >= 0.0:
                        self.last_known_wallet = val
                    return val
            return self.last_known_wallet
        except Exception as e:
            logger.warning(f"Error fetching wallet balance: {e}")
            return self.last_known_wallet

    async def get_account_summary(self) -> Dict[str, float]:
        """
        Fetches comprehensive account metrics in a single API call:
        - total_equity: Mark-to-Market portfolio equity (totalMarginBalance)
        - available_balance: Free margin for placing orders (availableBalance)
        - wallet_balance: Unleveraged cash balance (totalWalletBalance)
        - unrealized_pnl: Open positions PnL (totalUnrealizedProfit)
        """
        if not self.api_key:
            paper_default = 1000.0
            eq = self.last_known_equity if self.last_known_equity > 0 else paper_default
            avail = self.last_known_balance if self.last_known_balance > 0 else paper_default
            wallet = self.last_known_wallet if self.last_known_wallet > 0 else paper_default
            return {
                "total_equity": eq,
                "available_balance": avail,
                "wallet_balance": wallet,
                "unrealized_pnl": 0.0
            }
        if self.is_banned():
            return {
                "total_equity": self.last_known_equity,
                "available_balance": self.last_known_balance,
                "wallet_balance": self.last_known_wallet,
                "unrealized_pnl": 0.0
            }

        now = time.time()
        if self._account_summary_cache is not None and (now - self._account_summary_cache_time) < self._account_summary_cache_ttl:
            return dict(self._account_summary_cache)

        try:
            acc = await self._request("GET", "/fapi/v2/account", signed=True)
            if not isinstance(acc, dict):
                raise ValueError(f"Unexpected account summary payload: {type(acc)}")

            raw_eq = acc.get("totalMarginBalance")
            raw_avail = acc.get("availableBalance")
            raw_wallet = acc.get("totalWalletBalance")
            upnl = float(acc.get("totalUnrealizedProfit") or 0.0)

            if raw_eq is not None:
                eq_val = float(raw_eq)
                if eq_val >= 0.0:
                    self.last_known_equity = eq_val
                out_eq = eq_val
            else:
                out_eq = self.last_known_equity

            if raw_avail is not None:
                avail_val = float(raw_avail)
                if avail_val >= 0.0:
                    self.last_known_balance = avail_val
                out_avail = avail_val
            else:
                out_avail = self.last_known_balance

            if raw_wallet is not None:
                wallet_val = float(raw_wallet)
                if wallet_val >= 0.0:
                    self.last_known_wallet = wallet_val
                out_wallet = wallet_val
            else:
                out_wallet = self.last_known_wallet

            summary = {
                "total_equity": out_eq,
                "available_balance": out_avail,
                "wallet_balance": out_wallet,
                "unrealized_pnl": upnl
            }
            if raw_eq is not None or raw_avail is not None or raw_wallet is not None:
                self._account_summary_cache = dict(summary)
                self._account_summary_cache_time = time.time()
            return summary
        except Exception as e:
            logger.warning(f"Error fetching account summary: {e}")
            return {
                "total_equity": self.last_known_equity,
                "available_balance": self.last_known_balance,
                "wallet_balance": self.last_known_wallet,
                "unrealized_pnl": 0.0
            }

    async def get_open_positions(self, symbol: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
        """
        Returns active futures positions with non-zero size.
        Returns None if a network/API exception occurs or if rate-limit ban is active,
        preventing false zero-position assumptions and triggering local failover.
        TR-032.1: Enforces 30.0s in-memory TTL caching with unified account-wide positionRisk.
        TR-032.2: Strict circuit-breaker cooldown respect (zero automatic mid-ban probing).
        """
        if not self.api_key:
            return []

        now = time.time()

        # Strict circuit-breaker cooldown respect (TR-032.2): Zero mid-ban probing
        if self.is_banned():
            if now - self._last_ban_warn_time > 60.0:
                self._last_ban_warn_time = now
                rem = max(0, int(self.banned_until - now))
                logger.warning(
                    f"[get_open_positions] Rate-limit ban active ({rem}s remaining). "
                    f"Returning None to trigger local database failover."
                )
            return None

        # Unified account-wide position cache check (TR-032.1)
        if self._positions_cache is not None and (now - self._positions_cache_time) < self._positions_cache_ttl:
            if symbol:
                sym_up = symbol.upper()
                return [dict(p) for p in self._positions_cache if p.get("symbol") == sym_up]
            return [dict(p) for p in self._positions_cache]

        try:
            # Always query account-wide positionRisk (Weight 5) to populate unified cache
            data = await self._request("GET", "/fapi/v2/positionRisk", {}, signed=True)
            if not isinstance(data, list):
                logger.warning(f"[get_open_positions] Unexpected non-list response from positionRisk: {data}")
                return None
            positions = []
            for p in data:
                amount = float(p.get("positionAmt", 0.0))
                if abs(amount) > 0.0:
                    positions.append({
                        "symbol": p["symbol"],
                        "side": "LONG" if amount > 0 else "SHORT",
                        "size": abs(amount),
                        "entry_price": float(p.get("entryPrice", 0.0)),
                        "mark_price": float(p.get("markPrice", 0.0)),
                        "unrealized_pnl": float(p.get("unRealizedProfit", 0.0)),
                        "leverage": int(p.get("leverage", 5))
                    })
            self._positions_cache = positions
            self._positions_cache_time = time.time()

            if symbol:
                sym_up = symbol.upper()
                return [dict(p) for p in positions if p.get("symbol") == sym_up]
            return [dict(p) for p in positions]
        except Exception as e:
            logger.warning(f"Error fetching position risk: {e}")
            return None

    async def create_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        quantity: Optional[float] = None,
        price: Optional[float] = None,
        stop_price: Optional[float] = None,
        reduce_only: bool = False,
        close_position: bool = False,
        time_in_force: Optional[str] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": order_type.upper(),
        }
        if price is not None:
            params["price"] = self.round_price(symbol, float(price))
            params["timeInForce"] = time_in_force or "GTC"
        if stop_price is not None:
            params["stopPrice"] = self.round_price(symbol, float(stop_price))
        if close_position:
            params["closePosition"] = "true"
        else:
            if quantity is not None:
                params["quantity"] = self.round_quantity(symbol, float(quantity))
            if reduce_only:
                params["reduceOnly"] = "true"

        res = await self._request("POST", "/fapi/v1/order", params, signed=True)
        self.invalidate_positions_cache()
        return res


    async def create_algo_order(
        self,
        symbol: str,
        side: str,
        order_type: str,
        trigger_price: float,
        quantity: Optional[float] = None,
        price: Optional[float] = None,
        reduce_only: bool = True,
        close_position: bool = False,
        working_type: str = "MARK_PRICE"
    ) -> Dict[str, Any]:
        """
        Places conditional algorithmic order (STOP_MARKET, TAKE_PROFIT_MARKET) via Binance Algo API.
        Enforces TR-002 (Anti-4120 compliance) and precision clamping.
        """
        params: Dict[str, Any] = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "algoType": "CONDITIONAL",
            "type": order_type.upper(),
            "triggerPrice": self.round_price(symbol, float(trigger_price)),
            "workingType": working_type,
        }
        if price is not None:
            params["price"] = self.round_price(symbol, float(price))

        if close_position:
            params["closePosition"] = "true"
            # Anti-4120: Binance Futures strictly forbids quantity or reduceOnly with closePosition=true
            params.pop("quantity", None)
            params.pop("reduceOnly", None)
        else:
            if quantity is not None:
                params["quantity"] = self.round_quantity(symbol, float(quantity))
            if reduce_only:
                params["reduceOnly"] = "true"

        res = await self._request("POST", "/fapi/v1/algoOrder", params, signed=True)
        self.invalidate_positions_cache()
        return res

    async def get_order(self, symbol: str, order_id: int) -> Dict[str, Any]:
        """Queries a single standard Futures order status/fill state by orderId."""
        if not self.api_key:
            return {}
        return await self._request(
            "GET",
            "/fapi/v1/order",
            {"symbol": symbol.upper(), "orderId": int(order_id)},
            signed=True,
        )

    async def cancel_order(self, symbol: str, order_id: int) -> Dict[str, Any]:
        """Cancels a single resting Futures order by orderId and invalidates position/summary caches."""
        if not self.api_key:
            return {"status": "CANCELED", "orderId": int(order_id)}
        res = await self._request(
            "DELETE",
            "/fapi/v1/order",
            {"symbol": symbol.upper(), "orderId": int(order_id)},
            signed=True,
        )
        self.invalidate_positions_cache()
        return res

    async def get_open_algo_orders(self, symbol: Optional[str] = None, raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """Returns all open algo conditional orders on Binance Futures."""
        if not self.api_key:
            return []
        if self.is_banned():
            if raise_on_error:
                raise RuntimeError("Binance REST client is currently rate-limit banned")
            return []
        try:
            params = {"symbol": symbol} if symbol else {}
            return await self._request("GET", "/fapi/v1/openAlgoOrders", params, signed=True)
        except Exception as e:
            logger.warning(f"Error fetching open algo orders: {e}")
            if raise_on_error:
                raise
            return []

    async def cancel_algo_order(self, symbol: str, algo_id: int) -> Dict[str, Any]:
        """Cancels a single conditional algo order by algoId without touching sibling orders."""
        if not self.api_key:
            return {"code": 200, "msg": "success"}
        res = await self._request(
            "DELETE",
            "/fapi/v1/algoOrder",
            {"symbol": symbol.upper(), "algoId": int(algo_id)},
            signed=True,
        )
        self.invalidate_positions_cache()
        return res

    async def cancel_all_open_orders(self, symbol: str) -> Dict[str, Any]:
        """Cancels all standard open orders for a symbol."""
        if not self.api_key:
            return {"code": 200, "msg": "success"}
        res = await self._request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol}, signed=True)
        self.invalidate_positions_cache()
        return res

    async def cancel_all_algo_orders(self, symbol: str) -> Dict[str, Any]:
        """Cancels all conditional algo orders (SL/TP) for a symbol."""
        if not self.api_key:
            return {"code": 200, "msg": "success"}
        try:
            res = await self._request("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": symbol}, signed=True)
            self.invalidate_positions_cache()
            return res
        except Exception as e:
            logger.warning(f"Error cancelling all algo orders for {symbol}: {e}")
            return {"error": str(e)}

    async def close_position_market(self, symbol: str, side: str, quantity: float) -> Dict[str, Any]:
        """Sends immediate reduce-only MARKET order to close an open futures position."""
        s = str(side).upper()
        if s in ("LONG", "SELL"):
            exit_side = "SELL"
        elif s in ("SHORT", "BUY"):
            exit_side = "BUY"
        else:
            exit_side = s
        return await self.create_order(
            symbol=symbol,
            side=exit_side,
            order_type="MARKET",
            quantity=quantity,
            reduce_only=True
        )

    async def set_leverage(self, symbol: str, leverage: int = 5) -> Dict[str, Any]:
        """Sets leverage for a specific symbol on Binance Futures."""
        if not self.api_key:
            return {"symbol": symbol, "leverage": leverage}
        try:
            res = await self._request("POST", "/fapi/v1/leverage", {"symbol": symbol, "leverage": leverage}, signed=True)
            logger.info(f"Binance Futures leverage set to {leverage}x for {symbol}.")
            return res
        except Exception as e:
            logger.warning(f"Could not set leverage to {leverage}x for {symbol}: {e}")
            return {"symbol": symbol, "leverage": leverage, "error": str(e)}

    async def set_margin_type(self, symbol: str, margin_type: str = "ISOLATED") -> bool:
        """
        Sets margin type (ISOLATED or CROSSED) on Binance Futures USD-M.
        Handles exchange error code -4046 ('No need to change margin type') as confirmed success.
        Enforces TR-023.
        """
        if not self.api_key:
            return True
        if self.is_banned():
            logger.debug(f"[set_margin_type] Rate-limit ban active, skipping margin type change for {symbol}.")
            return False
        try:
            params = {"symbol": symbol.upper(), "marginType": margin_type.upper()}
            await self._request("POST", "/fapi/v1/marginType", params, signed=True)
            logger.info(f"Binance Futures margin type set to {margin_type.upper()} for {symbol.upper()}.")
            return True
        except Exception as e:
            err_str = str(e)
            if "-4046" in err_str or "No need to change margin type" in err_str:
                logger.debug(f"Margin type for {symbol.upper()} is already {margin_type.upper()} (-4046).")
                return True
            logger.warning(f"Could not set margin type to {margin_type} for {symbol}: {e}")
            return False

    async def refresh_exchange_info(self, min_listing_age_days: int = 7, force: bool = False) -> Dict[str, SymbolSpec]:
        """
        Fetches and caches Stage 0 SymbolRegistry metadata from /fapi/v1/exchangeInfo (6h TTL, Weight 1).
        Filters strictly for:
        - contractType == "PERPETUAL"
        - quoteAsset == "USDT"
        - status == "TRADING"
        - onboardDate >= min_listing_age_days old
        """
        now = time.time()
        if not force and self.symbol_specs and (now - self._exchange_info_time) < self._exchange_info_ttl:
            return self.symbol_specs
        if self.is_banned():
            return self.symbol_specs

        try:
            data = await self._request("GET", "/fapi/v1/exchangeInfo", signed=False)
            symbols_raw = data.get("symbols", []) if isinstance(data, dict) else []
            if not symbols_raw:
                return self.symbol_specs

            now_ms = int(now * 1000)
            min_age_ms = max(0, int(min_listing_age_days)) * 86400 * 1000
            parsed_specs: Dict[str, SymbolSpec] = {}

            for s_info in symbols_raw:
                if not isinstance(s_info, dict):
                    continue
                if s_info.get("contractType") != "PERPETUAL":
                    continue
                if s_info.get("quoteAsset") != "USDT":
                    continue
                if s_info.get("status") != "TRADING":
                    continue

                sym = str(s_info.get("symbol", "")).upper()
                if not sym:
                    continue

                onboard_date = int(s_info.get("onboardDate", 0) or 0)
                if onboard_date > 0 and min_age_ms > 0 and (now_ms - onboard_date) < min_age_ms:
                    continue

                tick_size = 0.01
                step_size = 0.01
                min_qty = 0.01
                min_notional = 5.0

                for f in s_info.get("filters", []):
                    if not isinstance(f, dict):
                        continue
                    f_type = f.get("filterType")
                    if f_type == "PRICE_FILTER":
                        tick_size = float(f.get("tickSize", tick_size) or tick_size)
                    elif f_type == "LOT_SIZE":
                        step_size = float(f.get("stepSize", step_size) or step_size)
                        min_qty = float(f.get("minQty", step_size) or step_size)
                    elif f_type == "MIN_NOTIONAL":
                        min_notional = float(f.get("notional") or f.get("minNotional") or min_notional)

                price_prec = step_to_precision(tick_size)
                qty_prec = step_to_precision(step_size)

                parsed_specs[sym] = SymbolSpec(
                    symbol=sym,
                    tick_size=tick_size,
                    price_precision=price_prec,
                    step_size=step_size,
                    min_qty=min_qty,
                    qty_precision=qty_prec,
                    min_notional=min_notional,
                    onboard_date=onboard_date,
                )

            if parsed_specs:
                self.symbol_specs = parsed_specs
                self._exchange_info_time = now
                logger.info(f"[SymbolRegistry] Hydrated {len(parsed_specs)} active USDT-M perpetual specifications from Binance exchangeInfo.")
        except Exception as e:
            logger.warning(f"Error refreshing Binance exchangeInfo: {e}")

        return self.symbol_specs

    async def refresh_all_funding_rates(self, force: bool = False) -> Dict[str, float]:
        """
        Fetches markPrice and lastFundingRate for ALL perpetual symbols in a single bulk /fapi/v1/premiumIndex call.
        Cached for 300s (TR-034 / Stage 1 All-Perp Radar).
        """
        now = time.time()
        if not force and self._all_funding_sync_time > 0 and (now - self._all_funding_sync_time) < 300.0:
            return {sym: info["rate"] for sym, info in self._funding_rate_cache.items()}
        if self.is_banned():
            return {sym: info["rate"] for sym, info in self._funding_rate_cache.items()}

        try:
            data = await self._request("GET", "/fapi/v1/premiumIndex", {}, signed=False)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and "symbol" in item and "lastFundingRate" in item:
                        sym = str(item["symbol"]).upper()
                        rate = float(item.get("lastFundingRate") or 0.0001)
                        mark_p = float(item.get("markPrice") or 0.0)
                        self._funding_rate_cache[sym] = {
                            "rate": rate,
                            "mark_price": mark_p,
                            "timestamp": now,
                        }
                self._all_funding_sync_time = now
        except Exception as e:
            logger.warning(f"Error refreshing bulk funding rates: {e}")

        return {sym: info["rate"] for sym, info in self._funding_rate_cache.items()}

    async def get_funding_rate(self, symbol: str) -> float:
        """
        Fetches current real funding rate for a symbol from Binance Futures premium index.
        Cached for 300s to avoid redundant network calls.
        """
        now = time.time()
        sym = symbol.upper()
        cached = self._funding_rate_cache.get(sym)
        if cached and (now - cached["timestamp"] < 300.0):
            return cached["rate"]

        default_rate = 0.0001
        try:
            data = await self._request("GET", "/fapi/v1/premiumIndex", {"symbol": sym}, signed=False)
            if isinstance(data, dict) and "lastFundingRate" in data:
                rate = float(data["lastFundingRate"])
                self._funding_rate_cache[sym] = {"rate": rate, "timestamp": now}
                return rate
            elif isinstance(data, list) and len(data) > 0 and "lastFundingRate" in data[0]:
                rate = float(data[0]["lastFundingRate"])
                self._funding_rate_cache[sym] = {"rate": rate, "timestamp": now}
                return rate
        except Exception as e:
            logger.warning(f"Error fetching funding rate for {symbol}: {e}")

        return cached["rate"] if cached else default_rate

    async def get_latest_user_trades(
        self,
        symbol: str,
        limit: int = 50,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Fetches user's executed trades for a symbol, including exact fill price, commission, and realized PnL.
        Accepts optional start_time / end_time in milliseconds to restrict results to recent fills.
        """
        if not self.api_key or self.is_banned():
            return []
        try:
            params: Dict[str, Any] = {"symbol": symbol.upper(), "limit": limit}
            if start_time is not None:
                params["startTime"] = int(start_time)
            if end_time is not None:
                params["endTime"] = int(end_time)
            res = await self._request("GET", "/fapi/v1/userTrades", params, signed=True)
            if isinstance(res, list):
                return res
            return []
        except Exception as e:
            logger.warning(f"Error fetching user trades for {symbol}: {e}")
            return []


