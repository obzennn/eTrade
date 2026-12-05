import aiohttp
import asyncio
import logging
import re
import time
from typing import Dict, Any, Optional
from datetime import datetime, timezone

from src.backend.config.settings import APP_NAME

logger = logging.getLogger("DiscordNotifier")

DISCORD_WEBHOOK_PATTERN = re.compile(
    r"^https://(?:(?:canary\.|ptb\.)?discord\.com|discordapp\.com)/api/webhooks/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/?$"
)


def is_valid_discord_webhook_url(url: str) -> bool:
    """Validates that a URL is strictly an official Discord webhook endpoint (SSRF prevention)."""
    if not url or not isinstance(url, str):
        return False
    clean = url.strip()
    if "\n" in clean or "\r" in clean or " " in clean:
        return False
    return bool(DISCORD_WEBHOOK_PATTERN.match(clean))


class DiscordNotifier:
    """Asynchronous Discord Webhook notifier with rich embed formatting."""

    def __init__(self, webhook_url: str = "", enabled: bool = True):
        self.webhook_url = webhook_url.strip()
        self.enabled = enabled and bool(self.webhook_url)
        self.session: Optional[aiohttp.ClientSession] = None
        self._last_rate_limit_alert: Dict[str, float] = {}
        self._lock: Optional[asyncio.Lock] = None
        self._last_send_time: float = 0.0
        self._min_send_interval: float = 1.0
        self.last_error: Optional[str] = None

    def update_webhook(self, webhook_url: str, enabled: bool = True) -> None:
        """Dynamically updates Discord webhook URL and enabled state."""
        self.webhook_url = webhook_url.strip()
        self.enabled = bool(enabled and self.webhook_url)
        self.last_error = None

    def _get_lock(self) -> asyncio.Lock:
        """Lazily initialize asyncio.Lock inside running loop context."""
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _format_price(price: float) -> str:
        if price < 1.0:
            return f"${price:,.4f}"
        if price < 10.0:
            return f"${price:,.3f}"
        return f"${price:,.2f}"

    async def _get_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5))
        return self.session

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()

    def _sanitize_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Trims embed descriptions to max 2048 chars, titles to max 256 chars,
        field values to max 1024 chars, and message content to max 2000 chars
        (appending '...' if truncated) to prevent Discord 400 Bad Request.
        """
        if not isinstance(payload, dict):
            return payload

        def _trim(text: Any, max_len: int) -> Any:
            if not isinstance(text, str):
                return text
            if len(text) > max_len:
                return text[: max_len - 3] + "..."
            return text

        sanitized = dict(payload)
        if "content" in sanitized and isinstance(sanitized["content"], str):
            sanitized["content"] = _trim(sanitized["content"], 2000)

        if "embeds" in sanitized and isinstance(sanitized["embeds"], list):
            sanitized_embeds = []
            for embed in sanitized["embeds"]:
                if isinstance(embed, dict):
                    emb = dict(embed)
                    if "title" in emb and isinstance(emb["title"], str):
                        emb["title"] = _trim(emb["title"], 256)
                    if "description" in emb and isinstance(emb["description"], str):
                        emb["description"] = _trim(emb["description"], 2048)
                    if "fields" in emb and isinstance(emb["fields"], list):
                        sanitized_fields = []
                        for field in emb["fields"]:
                            if isinstance(field, dict):
                                f = dict(field)
                                if "value" in f and isinstance(f["value"], str):
                                    f["value"] = _trim(f["value"], 1024)
                                if "name" in f and isinstance(f["name"], str):
                                    f["name"] = _trim(f["name"], 256)
                                sanitized_fields.append(f)
                            else:
                                sanitized_fields.append(field)
                        emb["fields"] = sanitized_fields
                    sanitized_embeds.append(emb)
                else:
                    sanitized_embeds.append(embed)
            sanitized["embeds"] = sanitized_embeds

        return sanitized

    async def _send_webhook(self, payload: Dict[str, Any], max_retries: int = 3) -> bool:
        payload = self._sanitize_payload(payload)
        if not self.enabled or not self.webhook_url:
            self.last_error = "Discord notifier is disabled or webhook URL is empty."
            return False

        # SSRF Defense-in-depth: Enforce strictly allowed Discord webhook endpoints
        if not is_valid_discord_webhook_url(self.webhook_url):
            self.last_error = f"Invalid Discord webhook URL format (SSRF blocked): {self.webhook_url[:35]}..."
            logger.error(f"Refusing to dispatch webhook to untrusted endpoint (SSRF blocked): {self.webhook_url[:35]}...")
            return False

        async with self._get_lock():
            session = await self._get_session()
            for attempt in range(max_retries):
                # Enforce minimum inter-message pacing to prevent Discord burst 429
                now = time.monotonic()
                elapsed = now - self._last_send_time
                if elapsed < self._min_send_interval:
                    await asyncio.sleep(self._min_send_interval - elapsed)

                try:
                    async with session.post(self.webhook_url, json=payload) as resp:
                        self._last_send_time = time.monotonic()
                        if resp.status in (200, 204):
                            self.last_error = None
                            logger.info("Discord notification sent successfully.")
                            return True
                        elif resp.status == 429:
                            retry_after = 1.0
                            try:
                                data = await resp.json()
                                if isinstance(data, dict) and "retry_after" in data:
                                    retry_after = float(data["retry_after"])
                            except Exception:
                                retry_header = resp.headers.get("Retry-After")
                                if retry_header:
                                    try:
                                        retry_after = float(retry_header)
                                    except ValueError:
                                        pass
                            logger.warning(
                                f"Discord webhook rate limited (429). Retrying after {retry_after:.2f}s "
                                f"(attempt {attempt + 1}/{max_retries})..."
                            )
                            if attempt < max_retries - 1:
                                await asyncio.sleep(retry_after + 0.1)
                                continue
                            self.last_error = f"Discord rate limited (429) after {max_retries} attempts."
                            return False
                        else:
                            err = await resp.text()
                            self.last_error = f"HTTP {resp.status}: {err}"
                            logger.warning(f"Discord webhook error ({resp.status}): {err}")
                            return False
                except Exception as e:
                    err_msg = str(e)
                    if "getaddrinfo failed" in err_msg or "Cannot connect to host" in err_msg or not err_msg.strip():
                        self.last_error = "DNS or network currently unreachable."
                        logger.warning("Failed to send Discord notification: DNS/network currently unreachable.")
                    else:
                        self.last_error = f"{type(e).__name__}: {err_msg}"
                        logger.warning(f"Failed to send Discord notification: {e}")
                    return False

            return False

    async def send_open_position_alert(self, trade: Dict[str, Any]) -> bool:
        """Sends clean compact embed for newly opened trading position."""
        if not self.enabled or not self.webhook_url:
            return False

        try:
            side = trade.get("side", "LONG").upper()
            symbol = trade.get("symbol", "BTCUSDT").upper()
            entry_price = float(trade.get("entry_price", 0.0))
            stop_loss = float(trade.get("stop_loss", 0.0))
            take_profit = float(trade.get("take_profit", 0.0))
            qty = float(trade.get("qty", 0.0))
            leverage = trade.get("leverage", 5)
            
            color = 0x10B981 if side == "LONG" else 0xEF4444  # Emerald green for Long, Crimson for Short
            base_coin = symbol.replace("USDT", "")
            
            if entry_price > 0:
                tp_pct = ((take_profit - entry_price) / entry_price) * 100 if side == "LONG" else ((entry_price - take_profit) / entry_price) * 100
                sl_pct = ((entry_price - stop_loss) / entry_price) * 100 if side == "LONG" else ((stop_loss - entry_price) / entry_price) * 100
            else:
                tp_pct = 0.0
                sl_pct = 0.0

            title_icon = "🟢" if side == "LONG" else "🔴"
            embed = {
                "title": f"{title_icon} POSITION OPENED: {side} {symbol} ({leverage}x)",
                "description": (
                    f"• **Entry:** `{self._format_price(entry_price)}` | **Size:** `{qty} {base_coin}`\n"
                    f"• **🎯 TP:** `{self._format_price(take_profit)}` (`+{abs(tp_pct):.2f}%`)\n"
                    f"• **🛑 SL:** `{self._format_price(stop_loss)}` (`-{abs(sl_pct):.2f}%`)"
                ),
                "color": color,
                "timestamp": self._now_iso()
            }

            payload = {
                "username": f"{APP_NAME} Sentinel",
                "embeds": [embed]
            }
            return await self._send_webhook(payload)
        except Exception as e:
            logger.warning(f"Error preparing open position alert: {e}")
            return False

    async def send_close_position_alert(self, close_data: Dict[str, Any]) -> bool:
        """Sends clean compact embed when an active position is closed."""
        if not self.enabled or not self.webhook_url:
            return False

        try:
            side = close_data.get("side", "LONG").upper()
            symbol = close_data.get("symbol", "BTCUSDT").upper()
            entry_price = float(close_data.get("entry_price", 0.0))
            exit_price = float(close_data.get("exit_price", 0.0))
            pnl = float(close_data.get("realized_pnl", 0.0))
            qty = float(close_data.get("qty", 0.0))
            exit_reason = close_data.get("reason", "TARGET_EXIT")
            leverage = close_data.get("leverage", 5)

            is_win = pnl >= 0
            color = 0x10B981 if is_win else 0xEF4444
            title_icon = "🎯" if is_win else "🛑"
            outcome_label = "Win" if is_win else "Loss"
            title = f"{title_icon} POSITION CLOSED: {symbol} ({outcome_label})"
            
            # Calculate ROI % on margin
            cost = (entry_price * qty) / leverage if leverage > 0 else (entry_price * qty)
            roi_pct = (pnl / cost) * 100 if cost > 0 else 0.0
            pnl_sign = "+" if is_win else ""

            embed = {
                "title": title,
                "description": (
                    f"• **PnL:** **`{pnl_sign}${pnl:,.2f}`** (`{pnl_sign}{roi_pct:.2f}%`)\n"
                    f"• **Reason:** `{exit_reason}`\n"
                    f"• **Entry:** `{self._format_price(entry_price)}` ➔ **Exit:** `{self._format_price(exit_price)}`"
                ),
                "color": color,
                "timestamp": self._now_iso()
            }

            payload = {
                "username": f"{APP_NAME} Settlement Officer",
                "embeds": [embed]
            }
            return await self._send_webhook(payload)
        except Exception as e:
            logger.warning(f"Error preparing close position alert: {e}")
            return False

    def update_webhook(self, webhook_url: str, enabled: bool = True):
        """Dynamically updates webhook URL and activation state without server restart."""
        self.webhook_url = webhook_url.strip()
        self.enabled = enabled and bool(self.webhook_url)
        logger.info(f"DiscordNotifier updated: enabled={self.enabled}, url_set={bool(self.webhook_url)}")

    async def send_system_startup_alert(self, startup_data: Dict[str, Any]) -> bool:
        """Sends rich embed when eTrade bot starts up and verifies Discord webhook."""
        if not self.enabled or not self.webhook_url:
            return False

        mode = startup_data.get("trading_mode", "TESTNET").upper()
        symbol = startup_data.get("symbol", "BTCUSDT")
        leverage = startup_data.get("leverage", 5)
        model = startup_data.get("model", "qwen2.5-coder:7b")
        equity = startup_data.get("equity", 0.0)

        embed = {
            "title": f"🚀 {APP_NAME} Sentinel Online ({mode} MODE)",
            "description": (
                f"Autonomous AI Crypto Trading Engine is now active on **{symbol}**.\n"
                f"5-Agent Trading Council initialized and monitoring market setups."
            ),
            "color": 0x3B82F6,  # Blue
            "fields": [
                {"name": "Mode", "value": f"`{mode}`", "inline": True},
                {"name": "Active Instrument", "value": f"`{symbol} ({leverage}x)`", "inline": True},
                {"name": "Initial Equity", "value": f"`${equity:,.2f}`", "inline": True},
                {"name": "AI Council Brain", "value": f"`{model}`", "inline": True},
                {"name": "Evaluation Gate", "value": "`Candle Close (15m)`", "inline": True},
                {"name": "Risk Protocol", "value": "`BR-002 / 1.5% Risk / 1:2 RR`", "inline": True},
            ],
            "footer": {"text": f"{APP_NAME} • System Governance & Telemetry"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Sentinel",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_heartbeat_alert(self, status: Dict[str, Any]) -> bool:
        """Sends periodic hourly portfolio health digest and screening status."""
        if not self.enabled or not self.webhook_url:
            return False

        equity = float(status.get("total_equity", 0.0))
        pnl = float(status.get("daily_pnl", 0.0))
        dd = float(status.get("daily_drawdown_pct", 0.0))
        symbol = status.get("active_symbol", "BTCUSDT")
        session = status.get("session", {}).get("active_session", "STANDARD")
        open_pos = int(status.get("open_positions_count", 0))
        uptime_h = round(status.get("uptime_seconds", 0) / 3600, 1)

        pnl_sign = "+" if pnl >= 0 else ""
        color = 0x10B981 if pnl >= 0 else (0xEF4444 if pnl < -10 else 0x64748B)

        embed = {
            "title": f"💓 {APP_NAME} Hourly Portfolio Digest",
            "description": f"Continuous operational health check for **{symbol}** futures.",
            "color": color,
            "fields": [
                {"name": "Total Equity", "value": f"`${equity:,.2f}`", "inline": True},
                {"name": "Daily PnL", "value": f"**`{pnl_sign}${pnl:,.2f}`**", "inline": True},
                {"name": "Daily Drawdown", "value": f"`{dd*100:.2f}%`", "inline": True},
                {"name": "Market Session (Sesi Pasar)", "value": f"**{session}**", "inline": True},
                {"name": "Open Positions", "value": f"`{open_pos} active`", "inline": True},
                {"name": "Uptime", "value": f"`{uptime_h}h`", "inline": True},
            ],
            "footer": {"text": f"{APP_NAME} Heartbeat • Continuous Council Monitoring"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Portfolio Monitor",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_error_alert(self, error_data: Dict[str, Any]) -> bool:
        """Sends high-priority alert when an order or exchange interaction encounters an error."""
        if not self.enabled or not self.webhook_url:
            return False

        symbol = error_data.get("symbol", "N/A")
        order_type = error_data.get("order_type", "ORDER")
        err_msg = str(error_data.get("error", "Unknown error"))[:300]
        price = error_data.get("price", "N/A")

        embed = {
            "title": f"⚠️ EXECUTION ALERT: {order_type} FAILED",
            "description": f"Encountered an exception while placing protective/entry order for **{symbol}**.",
            "color": 0xF59E0B,  # Amber
            "fields": [
                {"name": "Symbol", "value": f"`{symbol}`", "inline": True},
                {"name": "Order Type", "value": f"`{order_type}`", "inline": True},
                {"name": "Target Price", "value": f"`${price}`", "inline": True},
                {"name": "Error Detail", "value": f"```{err_msg}```", "inline": False},
                {"name": "Safeguard", "value": "In-memory tick monitor active as fallback", "inline": False}
            ],
            "footer": {"text": f"{APP_NAME} Execution Guard"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Execution Officer",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_reconciliation_alert(self, recon_data: Dict[str, Any]) -> bool:
        """Sends alert when an orphaned Binance position is auto-adopted into active monitoring."""
        if not self.enabled or not self.webhook_url:
            return False

        symbol = recon_data.get("symbol", "BTCUSDT")
        side = recon_data.get("side", "LONG")
        size = recon_data.get("size", 0.0)
        entry_price = recon_data.get("entry_price", 0.0)
        sl = recon_data.get("stop_loss", 0.0)
        tp = recon_data.get("take_profit", 0.0)

        embed = {
            "title": f"🔄 POSITION AUTO-RECONCILED: {side} {symbol}",
            "description": (
                f"An active futures position on Binance was detected without an SQLite tracking entry.\n"
                f"**Self-Healing Protocol activated:** Adopted position into active monitoring with protective SL/TP brackets."
            ),
            "color": 0x8B5CF6,  # Purple
            "fields": [
                {"name": "Pair & Side", "value": f"`{side} {symbol}`", "inline": True},
                {"name": "Position Size", "value": f"`{size}`", "inline": True},
                {"name": "Entry Price", "value": f"`${entry_price:,.2f}`", "inline": True},
                {"name": "Adopted SL", "value": f"`${sl:,.2f}`", "inline": True},
                {"name": "Adopted TP", "value": f"`${tp:,.2f}`", "inline": True},
                {"name": "Status", "value": "**ACTIVE & MONITORED**", "inline": True}
            ],
            "footer": {"text": f"{APP_NAME} Self-Healing Engine (BR-009)"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Risk Officer",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_trade_alert(self, trade: Dict[str, Any]) -> bool:
        """Alias for send_open_position_alert for backward compatibility."""
        return await self.send_open_position_alert(trade)

    async def send_panic_alert(self, panic_data: Dict[str, Any]) -> bool:
        """Sends critical emergency alert when Panic button is pressed."""
        embed = {
            "title": "🚨 EMERGENCY PANIC TRIGGERED",
            "description": "**All open orders have been cancelled and active futures positions flattened!**",
            "color": 0xEF4444,  # Red
            "fields": [
                {"name": "Positions Closed", "value": str(panic_data.get("closed_positions_count", 0)), "inline": True},
                {"name": "Orders Cancelled", "value": str(panic_data.get("cancelled_orders_count", 0)), "inline": True},
                {"name": "Status", "value": "SYSTEM SAFE & NEUTRAL", "inline": True}
            ],
            "footer": {"text": f"{APP_NAME} Emergency Protocol"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Risk Officer",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_killswitch_alert(self, drawdown_pct: float, max_limit: float = 0.03) -> bool:
        """Sends alert when daily drawdown killswitch is triggered."""
        embed = {
            "title": "⚠️ DAILY DRAWDOWN KILLSWITCH ACTIVATED",
            "description": f"Portfolio reached daily drawdown limit (**{drawdown_pct*100:.2f}%** >= **{max_limit*100:.1f}%**). New trading paused for 24h.",
            "color": 0xF59E0B,  # Amber
            "fields": [
                {"name": "Current Drawdown", "value": f"`{drawdown_pct*100:.2f}%`", "inline": True},
                {"name": "Max Allowed", "value": f"`{max_limit*100:.1f}%`", "inline": True},
                {"name": "Action Taken", "value": "All new entries blocked (BR-002)", "inline": True}
            ],
            "footer": {"text": f"{APP_NAME} Risk Veto Agent"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Risk Officer",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_consensus_alert(self, deliberation: Dict[str, Any]) -> bool:
        """Sends summary of AI Trading Council consensus when trade is approved."""
        decision = deliberation.get("decision", "APPROVED")
        action = deliberation.get("action", "LONG")
        symbol = deliberation.get("symbol", "BTCUSDT")
        color = 0x10B981 if action == "LONG" else 0xEF4444

        embed = {
            "title": f"🧠 AI Trading Council: {decision} ({action} {symbol})",
            "description": f"5-Agent Council deliberated on **{symbol}** and approved an institutional setup.",
            "color": color,
            "fields": [
                {"name": "Target Symbol", "value": f"`{symbol}`", "inline": True},
                {"name": "Proposed Action", "value": f"**{action}**", "inline": True},
                {"name": "Macro Regime", "value": f"`{deliberation.get('macro_regime', 'N/A')}`", "inline": True},
                {"name": "Quant Signal", "value": f"`{deliberation.get('quant_signal', 'N/A')}`", "inline": True},
                {"name": "Optimal Order", "value": f"`{deliberation.get('optimal_order_type', 'LIMIT')}`", "inline": True},
                {"name": "Risk Decision", "value": f"`{deliberation.get('risk_decision', 'APPROVED')}`", "inline": True},
                {"name": "Council Rationale", "value": deliberation.get("risk_reason", "—")[:250], "inline": False},
            ],
            "footer": {"text": f"{APP_NAME} • 5-Agent Trading Council"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Council",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_system_down_alert(self, shutdown_data: Dict[str, Any]) -> bool:
        """Sends critical alert when eTrade bot shuts down or goes offline."""
        if not self.enabled or not self.webhook_url:
            return False

        reason = shutdown_data.get("reason", "Manual or System Shutdown")
        mode = shutdown_data.get("trading_mode", "TESTNET").upper()
        symbol = shutdown_data.get("symbol", "BTCUSDT")
        equity = float(shutdown_data.get("equity", 0.0))
        open_pos = int(shutdown_data.get("open_positions_count", 0))
        uptime_s = float(shutdown_data.get("uptime_seconds", 0.0))
        uptime_h = round(uptime_s / 3600, 2)

        pos_warning = (
            f"⚠️ **{open_pos} open position(s) remain active on exchange!**"
            if open_pos > 0
            else "✅ No open positions remaining (Portfolio Flat)."
        )

        embed = {
            "title": f"🛑 {APP_NAME} Sentinel Offline ({mode} MODE)",
            "description": (
                f"{APP_NAME} autonomous trading service has stopped.\n"
                f"**Reason:** `{reason}`\n\n"
                f"{pos_warning}"
            ),
            "color": 0xEF4444,  # Crimson Red
            "fields": [
                {"name": "Trading Mode", "value": f"`{mode}`", "inline": True},
                {"name": "Active Instrument", "value": f"`{symbol}`", "inline": True},
                {"name": "Final Equity", "value": f"`${equity:,.2f}`", "inline": True},
                {"name": "Open Positions", "value": f"`{open_pos} active`", "inline": True},
                {"name": "Session Uptime", "value": f"`{uptime_h}h` ({int(uptime_s)}s)", "inline": True},
                {"name": "Safeguard State", "value": "`Daemons halted / Webhooks closing`", "inline": True},
            ],
            "footer": {"text": f"{APP_NAME} • System Governance & Telemetry"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Sentinel",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_api_rate_limit_alert(self, limit_data: Dict[str, Any], min_interval_seconds: float = 60.0) -> bool:
        """Sends alert when an external exchange or LLM API rate limit / cooldown is triggered."""
        if not self.enabled or not self.webhook_url:
            return False

        provider = str(limit_data.get("provider", "External API"))
        now = time.time()
        # Throttling to prevent spamming Discord channel in case of rapid retries
        if now - self._last_rate_limit_alert.get(provider, 0.0) < min_interval_seconds:
            logger.info(f"Skipping duplicate Discord rate limit alert for '{provider}' (throttled).")
            return False
        self._last_rate_limit_alert[provider] = now

        status_code = limit_data.get("status_code", 429)
        reason = limit_data.get("reason", "API rate limit threshold exceeded.")
        fallback = limit_data.get("fallback", "Automated fallback activated.")
        cooldown = limit_data.get("cooldown", "Temporary backoff")

        embed = {
            "title": f"⚠️ API RATE LIMIT ALERT: {provider} (HTTP {status_code})",
            "description": (
                f"External provider **{provider}** signaled a rate limit or cooldown.\n"
                f"System rate-limit circuit breaker triggered to protect API keys and IP reputation."
            ),
            "color": 0xF59E0B,  # Amber
            "fields": [
                {"name": "Provider", "value": f"**{provider}**", "inline": True},
                {"name": "HTTP Status", "value": f"`{status_code}`", "inline": True},
                {"name": "Cooldown Period", "value": f"`{cooldown}`", "inline": True},
                {"name": "Trigger Reason", "value": f"```{str(reason)[:250]}```", "inline": False},
                {"name": "Automated Safeguard / Fallback", "value": f"🛡️ {fallback}", "inline": False}
            ],
            "footer": {"text": f"{APP_NAME} Resilience Engine • Circuit Breaker"},
            "timestamp": self._now_iso()
        }

        payload = {
            "username": f"{APP_NAME} Resilience Sentinel",
            "embeds": [embed]
        }
        return await self._send_webhook(payload)

    async def send_trailing_stop_alert(self, trail_data: Dict[str, Any]) -> bool:
        """Sends rich embed when a Stop Loss is moved to Breakeven or ratcheted by ATR Trailing Stop."""
        if not self.enabled or not self.webhook_url:
            return False

        try:
            symbol = trail_data.get("symbol", "BTCUSDT")
            side = trail_data.get("side", "LONG")
            stage = trail_data.get("stage", "BREAKEVEN")
            entry_price = float(trail_data.get("entry_price", 0.0))
            current_price = float(trail_data.get("current_price", 0.0))
            peak_price = float(trail_data.get("peak_price", 0.0))
            new_stop = float(trail_data.get("new_stop", 0.0))
            unrealized_pnl = float(trail_data.get("unrealized_pnl", 0.0))
            r_mult = float(trail_data.get("r_mult", 1.0))

            if stage == "BREAKEVEN":
                title = f"🛡️ STOP LOSS MOVED TO BREAKEVEN: {side} {symbol}"
                desc = (
                    f"Position reached **+{r_mult:.1f}R** profit (+${unrealized_pnl:.2f}).\n"
                    f"Stop Loss ratcheted to **{self._format_price(new_stop)}** (Entry + fee buffer). Risk is now **ZERO**."
                )
                color = 0x3B82F6  # Blue
            else:
                title = f"🎯 DYNAMIC TRAILING STOP ACTIVATED: {side} {symbol}"
                desc = (
                    f"Position reached peak price of **{self._format_price(peak_price)}** (+${unrealized_pnl:.2f} floating gain).\n"
                    f"Trailing Stop ratcheted to **{self._format_price(new_stop)}** to lock in profits."
                )
                color = 0x6366F1  # Indigo

            embed = {
                "title": title,
                "description": desc,
                "color": color,
                "fields": [
                    {"name": "Pair & Side", "value": f"`{side} {symbol}`", "inline": True},
                    {"name": "Current Mark Price", "value": f"`{self._format_price(current_price)}`", "inline": True},
                    {"name": "Peak High-Water Mark", "value": f"`{self._format_price(peak_price)}`", "inline": True},
                    {"name": "Entry Price", "value": f"`{self._format_price(entry_price)}`", "inline": True},
                    {"name": "New Protected Stop", "value": f"**`{self._format_price(new_stop)}`**", "inline": True},
                    {"name": "Floating Unrealized PnL", "value": f"**`+${unrealized_pnl:,.2f}`** (`+{r_mult:.1f}R`)", "inline": True},
                ],
                "footer": {"text": f"{APP_NAME} Dynamic Profit Protection Engine (BR-015)"},
                "timestamp": self._now_iso()
            }

            payload = {
                "username": f"{APP_NAME} Risk Officer",
                "embeds": [embed]
            }
            return await self._send_webhook(payload)
        except Exception as e:
            logger.warning(f"Error sending trailing stop alert: {e}")
            return False


