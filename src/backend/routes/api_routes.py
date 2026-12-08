from fastapi import APIRouter, HTTPException, Query, Depends
from typing import Optional, List, Dict, Any
import time
import os
import re
import logging
from pathlib import Path

logger = logging.getLogger("APIRoutes")

from src.backend.models.schemas import (
    SystemStatusResponse,
    ResetKillswitchResponse,
    ResetCircuitBreakerResponse,
    AgentCouncilStatusResponse,
    TradeEvaluationRequest,
    TradeEvaluationResponse,
    EvaluationDetails,
    PositionDTO,
    ClosePositionRequest,
    ClosePositionResponse,
    TradeDTO,
    AgentReflectionDTO,
    PaginatedTradesResponse,
    PanicResponse,
    BacktestRequest,
    BacktestResponse,
    TradeAuditResponse
)
from src.backend.config.settings import APP_NAME
from src.backend.core.bot import TradingBot
from src.backend.services.backtest_service import BacktestService
from src.backend.services.discord_notifier import is_valid_discord_webhook_url

router = APIRouter(prefix="/api/v1", tags=[f"{APP_NAME} API"])

_bot_instance: Optional[TradingBot] = None


def set_bot_instance(bot: TradingBot):
    global _bot_instance
    _bot_instance = bot


def get_bot() -> TradingBot:
    if _bot_instance is None:
        raise HTTPException(status_code=503, detail="TradingBot is not yet initialized.")
    return _bot_instance


@router.get("/status", response_model=SystemStatusResponse)
async def get_system_status(bot: TradingBot = Depends(get_bot)):
    """Returns real-time system and bot operational status."""
    return bot.get_system_status()


@router.get("/agents/status", response_model=AgentCouncilStatusResponse)
async def get_agent_council_status(bot: TradingBot = Depends(get_bot)):
    """Returns live status of all 5 AI agents in the council."""
    is_healthy = await bot.llm_client.check_health()
    council_info = bot.council_coordinator.get_council_status()
    council_info["llm_connected"] = is_healthy
    return council_info


@router.post("/agents/evaluate", response_model=TradeEvaluationResponse)
async def evaluate_agent_council(req: TradeEvaluationRequest, bot: TradingBot = Depends(get_bot)):
    """Triggers manual or test evaluation through the 5-agent council."""
    risk_metrics = await bot.risk_service.update_equity_metrics()
    binance_positions = await bot.binance_client.get_open_positions() or []
    sqlite_open = await bot.db.get_open_trades()
    open_positions_count = max(len(binance_positions), len(sqlite_open))

    funding_rate = await bot.binance_client.get_funding_rate(req.symbol) if hasattr(bot.binance_client, "get_funding_rate") else 0.0001
    eval_atr = req.atr if (req.atr and req.atr > 0) else max(req.price * 0.005, req.price * 0.01)
    session_info = bot.market_screener.get_session_info() if hasattr(bot, "market_screener") else {}
    sym_spec = bot.binance_client.get_symbol_spec(req.symbol) if hasattr(bot.binance_client, "get_symbol_spec") else None
    deliberation = await bot.council_coordinator.evaluate_market_setup(
        symbol=req.symbol,
        price=req.price,
        ema_200=req.ema_200,
        rsi=req.rsi,
        volume=req.volume,
        vol_sma=req.vol_sma,
        atr=eval_atr,
        price_24h_change_pct=0.0,
        funding_rate=funding_rate,
        best_bid=req.price * 0.9999,
        best_ask=req.price * 1.0001,
        order_book_imbalance=0.0,
        total_equity=risk_metrics["total_equity"],
        daily_drawdown_pct=risk_metrics["daily_drawdown_pct"],
        open_positions_count=open_positions_count,
        symbol_spec=sym_spec,
        is_asia=session_info.get("is_asia_defense", session_info.get("is_asia")),
    )

    return TradeEvaluationResponse(
        decision=deliberation["decision"],
        consensus=deliberation["consensus"],
        details=EvaluationDetails(
            macro_regime=deliberation["macro_regime"],
            quant_signal=deliberation["quant_signal"],
            risk_veto=deliberation["risk_decision"],
            risk_reason=deliberation.get("risk_reason"),
            optimal_order_type=deliberation["optimal_order_type"]
        )
    )


async def _build_fallback_position(t: Dict[str, Any], bot: TradingBot) -> Dict[str, Any]:
    """Hydrates a position dictionary from a SQLite open trade record when exchange position sync is delayed."""
    sym = t["symbol"]
    current_price = 0.0
    if hasattr(bot, "data_fetcher"):
        if getattr(bot.data_fetcher, "symbol", "") == sym:
            current_price = float(getattr(bot.data_fetcher, "latest_price", 0.0) or 0.0)
        elif hasattr(bot.data_fetcher, "market_tickers") and isinstance(bot.data_fetcher.market_tickers, dict):
            tk = bot.data_fetcher.market_tickers.get(sym)
            if isinstance(tk, dict) and tk.get("price"):
                current_price = float(tk["price"])
    if current_price <= 0.0:
        try:
            current_price = await bot.binance_client.get_ticker_price(sym)
        except Exception:
            current_price = 0.0

    price = current_price or float(t["entry_price"])
    side = t["side"].upper()
    pnl = (price - float(t["entry_price"])) * float(t["qty"]) if side == "LONG" else (float(t["entry_price"]) - price) * float(t["qty"])
    return {
        "symbol": sym,
        "side": side,
        "size": float(t["qty"]),
        "entry_price": float(t["entry_price"]),
        "mark_price": price,
        "unrealized_pnl": round(pnl, 2),
        "leverage": int(t.get("leverage") or bot.config.LEVERAGE),
        "stop_loss": float(t["stop_loss"]) if t.get("stop_loss") else None,
        "take_profit": float(t["take_profit"]) if t.get("take_profit") else None,
        "trailing_stop": float(t["trailing_stop"]) if t.get("trailing_stop") else None,
        "highest_price": float(t["highest_price"]) if t.get("highest_price") else None,
        "entry_time": str(t.get("entry_time") or t.get("created_at") or "") or None
    }


@router.get("/positions", response_model=List[PositionDTO])
async def get_positions(bot: TradingBot = Depends(get_bot)):
    """Returns active open positions from Binance Futures, enriched with SQLite trade metadata, with multi-source fallback."""
    open_trades = await bot.db.get_open_trades()
    trade_by_sym = {t["symbol"]: t for t in open_trades}

    binance_positions = await bot.binance_client.get_open_positions()

    # 1. If Binance returned active positions, merge and enrich with SQLite metadata
    if binance_positions:
        seen_symbols = set()
        merged = []
        for bp in binance_positions:
            sym = bp["symbol"]
            seen_symbols.add(sym)
            t = trade_by_sym.get(sym)
            if t:
                bp["stop_loss"] = float(t["stop_loss"]) if t.get("stop_loss") else None
                bp["take_profit"] = float(t["take_profit"]) if t.get("take_profit") else None
                bp["trailing_stop"] = float(t["trailing_stop"]) if t.get("trailing_stop") else None
                bp["highest_price"] = float(t["highest_price"]) if t.get("highest_price") else None
                bp["entry_time"] = str(t.get("entry_time") or t.get("created_at") or "") or None
            merged.append(bp)

        # Include any open trade in SQLite not reported yet by Binance (exchange sync gap)
        for t in open_trades:
            if t["symbol"] not in seen_symbols:
                merged.append(await _build_fallback_position(t, bot))
        return merged

    # 2. Fallback to SQLite open trades (simulated mode, API ban, rate-limit cooldown, or exchange sync delay)
    if not open_trades:
        return []

    return [await _build_fallback_position(t, bot) for t in open_trades]


@router.get("/trades", response_model=PaginatedTradesResponse)
async def get_trades(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    symbol: Optional[str] = None,
    bot: TradingBot = Depends(get_bot)
):
    """Returns paginated trade history from SQLite database."""
    data = await bot.db.get_trades(limit=limit, page=page, symbol=symbol)
    for item in data.get("items", []):
        if "price" not in item or item["price"] is None:
            item["price"] = item.get("entry_price", 0.0)
        if "timestamp" not in item or item["timestamp"] is None:
            item["timestamp"] = str(item.get("created_at") or item.get("entry_time") or "")
    return PaginatedTradesResponse(**data)


@router.post("/panic", response_model=PanicResponse)
async def trigger_emergency_panic(symbol: Optional[str] = None, bot: TradingBot = Depends(get_bot)):
    """Cancels all open orders and liquidates active positions immediately."""
    result = await bot.execution_service.emergency_panic_close(symbol)
    return PanicResponse(**result)


@router.post("/bot/reset-killswitch", response_model=ResetKillswitchResponse)
async def reset_killswitch(bot: TradingBot = Depends(get_bot)) -> Dict[str, Any]:
    """Manually resets the killswitch and aligns peak_equity to current balance."""
    if hasattr(bot.risk_service, "reset_killswitch_async"):
        await bot.risk_service.reset_killswitch_async()
    else:
        bot.risk_service.reset_killswitch()
    return {
        "status": "success",
        "message": "Killswitch reset successfully.",
        "peak_equity": bot.risk_service.peak_equity,
        "current_equity": bot.risk_service.current_equity,
        "killswitch_active": bot.risk_service.killswitch_active
    }


@router.post("/bot/reset-circuit-breaker", response_model=ResetCircuitBreakerResponse)
async def reset_circuit_breaker(
    probe: bool = Query(True, description="Probe Binance exchange health before clearing ban"),
    bot: TradingBot = Depends(get_bot)
) -> Dict[str, Any]:
    """
    TR-022: Probes exchange health and resets Binance rate-limit circuit breaker.
    Allows manual or dashboard-driven early recovery once network/IP issues clear.
    """
    if probe and hasattr(bot.binance_client, "probe_circuit_breaker"):
        success = await bot.binance_client.probe_circuit_breaker()
        if not success:
            rem = max(0, int(bot.binance_client.banned_until - time.time()))
            ban_utc = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(bot.binance_client.banned_until))
            return {
                "status": "warning",
                "message": f"Probe detected Binance rate-limit ban is still active ({rem}s remaining until {ban_utc}).",
                "is_banned": True,
                "banned_until_utc": ban_utc
            }

    # Unconditional or post-probe reset
    bot.binance_client.reset_circuit_breaker()
    return {
        "status": "success",
        "message": "Binance rate-limit circuit breaker successfully reset. Outbound REST calls resumed.",
        "is_banned": False,
        "banned_until_utc": None
    }



@router.post("/backtest/run", response_model=BacktestResponse)
async def run_backtest(req: BacktestRequest, bot: TradingBot = Depends(get_bot)):
    """Runs an event-driven 15m OHLCV candle backtest with fees and slippage."""
    service = BacktestService(
        binance_client=bot.binance_client,
        data_fetcher=getattr(bot, "data_fetcher", None),
        config=bot.config,
    )
    result = await service.run(
        symbol=req.symbol,
        days=req.days,
        initial_equity=req.initial_equity,
        strategy=req.strategy,
    )
    return BacktestResponse(**result)


@router.get("/trades/audit", response_model=TradeAuditResponse)
async def get_trades_audit(
    symbol: Optional[str] = None,
    days: int = Query(0, ge=0, le=365),
    bot: TradingBot = Depends(get_bot),
):
    """Returns ground-truth Historical Trade Audit KPIs directly from SQLite closed trades."""
    audit = await bot.db.get_historical_trade_audit(symbol=symbol, days=days)
    return TradeAuditResponse(**audit)


@router.get("/screening/status")
async def get_market_screening_status(bot: TradingBot = Depends(get_bot)) -> Dict[str, Any]:
    """Returns the latest multi-asset market screening report and session information."""
    return await bot.get_screening_status()


@router.post("/screening/run")
async def trigger_market_screening(bot: TradingBot = Depends(get_bot)) -> Dict[str, Any]:
    """Triggers an immediate on-demand screening across the watchlist."""
    return await bot.run_market_screening()


@router.post("/positions/close", response_model=ClosePositionResponse)
async def close_position(
    payload: Optional[ClosePositionRequest] = None,
    symbol: Optional[str] = Query(None),
    bot: TradingBot = Depends(get_bot)
) -> Dict[str, Any]:
    """
    Manually closes an active futures position on Binance and settles SQLite tracking.
    Accepts symbol from either JSON request body {"symbol": "..."} or query parameter ?symbol=...
    """
    chosen_symbol = symbol or (payload.symbol if payload else None) or bot.config.SYMBOL
    target_symbol = chosen_symbol.upper()
    return await bot.execution_service.close_position_manual(target_symbol)


@router.get("/agents/reflections", response_model=List[AgentReflectionDTO])
async def get_agent_reflections(
    limit: int = Query(10, ge=1, le=50),
    bot: TradingBot = Depends(get_bot)
):
    """Returns recent post-trade retrospective audit reflections."""
    return await bot.db.get_latest_reflections(limit=limit)


@router.get("/agents/logs")
async def get_agent_logs(
    limit: int = Query(20, ge=1, le=100),
    bot: TradingBot = Depends(get_bot)
) -> List[Dict[str, Any]]:
    """Returns recent 5-Agent Council deliberation logs from SQLite."""
    return await bot.db.get_latest_agent_logs(limit=limit)



def _sync_discord_from_env(bot: TradingBot) -> None:
    """Hot-reloads DISCORD_WEBHOOK_URL and DISCORD_ENABLED from .env on disk if edited while server is running."""
    if "PYTEST_CURRENT_TEST" in os.environ:
        return
    try:
        from dotenv import dotenv_values
        env_path = Path(__file__).resolve().parent.parent.parent.parent / ".env"
        if not env_path.exists():
            return
        vals = dotenv_values(env_path)
        env_url = (vals.get("DISCORD_WEBHOOK_URL") or "").strip()
        if env_url.endswith("/webhooks/test/123") or "your_webhook_id" in env_url:
            env_url = ""
        raw_enabled = str(vals.get("DISCORD_ENABLED", "true")).strip().lower()
        env_enabled = raw_enabled in ("true", "1", "yes") and bool(env_url)
        # If user filled a valid webhook URL in .env, sync it into the running bot instance
        if env_url != bot.discord_notifier.webhook_url or env_enabled != bot.discord_notifier.enabled:
            bot.discord_notifier.update_webhook(env_url, env_enabled)
            if hasattr(bot, "config"):
                bot.config.DISCORD_WEBHOOK_URL = env_url
                bot.config.DISCORD_ENABLED = env_enabled
    except Exception as e:
        logger.debug(f"Could not hot-reload Discord settings from .env: {e}")


@router.get("/settings/discord")
async def get_discord_settings(bot: TradingBot = Depends(get_bot)) -> Dict[str, Any]:
    """Returns Discord webhook configuration and status without exposing full secret token."""
    _sync_discord_from_env(bot)
    url = bot.discord_notifier.webhook_url
    masked = f"{url[:33]}...{url[-6:]}" if len(url) > 40 else ("Configured" if url else "Not Configured")
    return {
        "enabled": bot.discord_notifier.enabled,
        "configured": bool(url),
        "masked_url": masked
    }


@router.post("/settings/discord")
async def update_discord_settings(
    payload: Dict[str, Any],
    bot: TradingBot = Depends(get_bot)
) -> Dict[str, Any]:
    """
    Dynamically updates Discord webhook URL and enabled status without restarting, persisting to disk/.env.
    Enforces OWASP A10:2021 SSRF and CWE-93 CRLF injection defenses.
    """
    raw_url = payload.get("webhook_url", "")
    webhook_url = str(raw_url).strip() if raw_url is not None else ""
    enabled = bool(payload.get("enabled", True))

    # 1. CRLF Injection Guard: Reject any newline or control characters
    if any(c in webhook_url for c in ("\r", "\n", "\0")):
        raise HTTPException(
            status_code=400,
            detail="Invalid Discord webhook URL: control characters and CRLF newlines are strictly forbidden."
        )

    # 2. SSRF Protection: Enforce strict allowlist matching official Discord webhook endpoints
    if webhook_url and not is_valid_discord_webhook_url(webhook_url):
        raise HTTPException(
            status_code=400,
            detail="Invalid Discord webhook URL format. Only official Discord webhook endpoints (https://discord.com/api/webhooks/<id>/<token>) are permitted."
        )

    bot.discord_notifier.update_webhook(webhook_url, enabled)

    # Persist in bot memory & environment
    if hasattr(bot, "config"):
        bot.config.DISCORD_WEBHOOK_URL = webhook_url
        bot.config.DISCORD_ENABLED = enabled
    if "PYTEST_CURRENT_TEST" not in os.environ:
        os.environ["DISCORD_WEBHOOK_URL"] = webhook_url
        os.environ["DISCORD_ENABLED"] = "true" if enabled else "false"

    # Persist to .env file on disk so changes survive process restarts (never mutate real workspace .env during pytest per TR-017)
    try:
        env_path = Path(__file__).resolve().parent.parent.parent.parent / ".env"
        is_pytest_real_env = (
            "PYTEST_CURRENT_TEST" in os.environ
            and "pytest" not in str(env_path).lower()
            and "temp" not in str(env_path).lower()
            and "tmp" not in str(env_path).lower()
        )
        if env_path.exists() and not is_pytest_real_env:
            content = env_path.read_text(encoding="utf-8")
            if re.search(r"^DISCORD_WEBHOOK_URL=.*$", content, flags=re.MULTILINE):
                content = re.sub(r"^DISCORD_WEBHOOK_URL=.*$", f"DISCORD_WEBHOOK_URL={webhook_url}", content, flags=re.MULTILINE)
            else:
                content += f"\nDISCORD_WEBHOOK_URL={webhook_url}\n"

            if re.search(r"^DISCORD_ENABLED=.*$", content, flags=re.MULTILINE):
                content = re.sub(r"^DISCORD_ENABLED=.*$", f"DISCORD_ENABLED={'true' if enabled else 'false'}", content, flags=re.MULTILINE)
            else:
                content += f"\nDISCORD_ENABLED={'true' if enabled else 'false'}\n"

            env_path.write_text(content, encoding="utf-8")
    except Exception as e:
        logger.warning(f"Could not persist Discord settings to .env file: {e}")

    return {
        "status": "success",
        "message": "Discord webhook settings updated.",
        "enabled": bot.discord_notifier.enabled,
        "configured": bool(bot.discord_notifier.webhook_url)
    }


@router.post("/settings/discord/test")
async def test_discord_webhook(bot: TradingBot = Depends(get_bot)) -> Dict[str, Any]:
    """Sends a real-time verification ping to the configured Discord channel."""
    _sync_discord_from_env(bot)
    if not bot.discord_notifier.webhook_url or not bot.discord_notifier.enabled:
        raise HTTPException(
            status_code=400,
            detail="Discord notifications are disabled or DISCORD_WEBHOOK_URL is empty."
        )
    success = await bot.discord_notifier._send_webhook({
        "content": f"🧪 **{APP_NAME} Sentinel**: Diagnostic ping confirmed! Discord notifications are fully operational."
    })
    if not success:
        last_err = getattr(bot.discord_notifier, "last_error", None)
        err_msg = f"Discord webhook returned error: {last_err}. Please check your webhook URL." if last_err else "Discord webhook returned error or failed to deliver. Please check the webhook URL."
        raise HTTPException(
            status_code=502,
            detail=err_msg
        )
    return {
        "status": "success",
        "message": "Test ping successfully received by Discord channel."
    }


