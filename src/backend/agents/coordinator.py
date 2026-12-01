import asyncio
import json
import logging
from typing import Dict, Any, List, Optional

from src.backend.agents.llm_client import LLMClient
from src.backend.agents.macro_agent import MacroSentimentAgent
from src.backend.agents.quant_agent import QuantStrategyAgent
from src.backend.agents.risk_agent import RiskVetoAgent
from src.backend.agents.sniper_agent import ExecutionSniperAgent
from src.backend.agents.reflection_agent import ReflectionAuditAgent
from src.backend.services.db_service import DBService
from src.backend.core.events import EventBus

logger = logging.getLogger("AgentCouncilCoordinator")


class AgentCouncilCoordinator:
    """Master Coordinator orchestrating the 5 AI Council agents into a cohesive consensus machine."""

    def __init__(
        self,
        llm_client: Optional[LLMClient] = None,
        db_service: Optional[DBService] = None,
        event_bus: Optional[EventBus] = None,
        risk_per_trade_pct: float = 0.015,
        max_daily_drawdown_pct: float = 0.04,
        min_rr_ratio: float = 2.0,
        leverage: int = 5,
        dynamic_leverage_enabled: bool = True,
        min_leverage: int = 2,
        max_leverage: int = 5,
        leverage_safety_buffer: float = 0.075,
        macro_directional_lock_enabled: bool = True,
        asian_session_defense_enabled: bool = True,
        asian_session_risk_multiplier: float = 0.5,
        min_sl_pct: float = 0.015,
        max_sl_pct: Optional[float] = None,
        max_risk_usdt: float = 35.0,
    ):
        self.client = llm_client
        self.db = db_service
        self.event_bus = event_bus
        self.leverage = leverage
        self.macro_directional_lock_enabled = macro_directional_lock_enabled
        self.asian_session_defense_enabled = asian_session_defense_enabled
        self.asian_session_risk_multiplier = asian_session_risk_multiplier
        self.max_sl_pct = max_sl_pct

        # Initialize the 5 Council Agents
        self.macro_agent = MacroSentimentAgent(self.client)
        self.quant_agent = QuantStrategyAgent(self.client)
        self.risk_agent = RiskVetoAgent(
            self.client,
            risk_per_trade_pct=risk_per_trade_pct,
            max_daily_drawdown_pct=max_daily_drawdown_pct,
            min_rr_ratio=min_rr_ratio,
            leverage=leverage,
            dynamic_leverage_enabled=dynamic_leverage_enabled,
            min_leverage=min_leverage,
            max_leverage=max_leverage,
            leverage_safety_buffer=leverage_safety_buffer,
            macro_directional_lock_enabled=macro_directional_lock_enabled,
            asian_session_defense_enabled=asian_session_defense_enabled,
            asian_session_risk_multiplier=asian_session_risk_multiplier,
            min_sl_pct=min_sl_pct,
            max_sl_pct=max_sl_pct,
            max_risk_usdt=max_risk_usdt
        )
        self.sniper_agent = ExecutionSniperAgent(self.client)
        self.reflection_agent = ReflectionAuditAgent(self.client, self.db)

        self.last_deliberation: Optional[Dict[str, Any]] = None

    def get_council_status(self) -> Dict[str, Any]:
        """Returns the status and last actions of all 5 agents."""
        return {
            "llm_connected": True,
            "active_model": self.client.primary_model if self.client else "algorithmic-fallback",
            "last_deliberation": self.last_deliberation,
            "agents": [
                {
                    "name": self.macro_agent.name,
                    "role": self.macro_agent.role,
                    "status": "IDLE" if not self.last_deliberation else "ACTIVE",
                    "last_action": "Macro Regime Analysis",
                    "last_output": self.last_deliberation.get("macro_regime") if self.last_deliberation else "N/A"
                },
                {
                    "name": self.quant_agent.name,
                    "role": self.quant_agent.role,
                    "status": "IDLE" if not self.last_deliberation else "ACTIVE",
                    "last_action": "Quant Signal Generation",
                    "last_output": self.last_deliberation.get("quant_signal") if self.last_deliberation else "N/A"
                },
                {
                    "name": self.risk_agent.name,
                    "role": self.risk_agent.role,
                    "status": "IDLE" if not self.last_deliberation else "ACTIVE",
                    "last_action": "Risk & Veto Verification",
                    "last_output": self.last_deliberation.get("risk_decision") if self.last_deliberation else "N/A"
                },
                {
                    "name": self.sniper_agent.name,
                    "role": self.sniper_agent.role,
                    "status": "IDLE" if not self.last_deliberation else "ACTIVE",
                    "last_action": "Order Flow Routing",
                    "last_output": self.last_deliberation.get("optimal_order_type") if self.last_deliberation else "N/A"
                },
                {
                    "name": self.reflection_agent.name,
                    "role": self.reflection_agent.role,
                    "status": getattr(self.reflection_agent, "status", "IDLE"),
                    "last_action": getattr(self.reflection_agent, "last_action", "Post-Trade Audit"),
                    "last_output": getattr(self.reflection_agent, "last_output", "IDLE")
                }
            ]
        }

    async def evaluate_market_setup(
        self,
        symbol: str,
        price: float,
        ema_200: float,
        rsi: float,
        volume: float,
        vol_sma: float,
        atr: float,
        price_24h_change_pct: float,
        funding_rate: float,
        best_bid: float,
        best_ask: float,
        order_book_imbalance: float,
        total_equity: float,
        daily_drawdown_pct: float,
        open_positions_count: int,
        news_summary: str = "",
        fvg_detected: bool = False,
        order_block_detected: bool = False,
        symbol_spec: Optional[Any] = None,
        is_asia: Optional[bool] = None,
        bullish_fvg: Optional[bool] = None,
        bearish_fvg: Optional[bool] = None,
        bullish_ob: Optional[bool] = None,
        bearish_ob: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """
        Runs the 5-Agent Council sequential evaluation pipeline:
        1. Macro Agent determines regime (deterministic).
        2. Quant Agent analyzes setup (LLM + deterministic fallback).
        3. Risk Agent enforces rules and veto (deterministic).
        4. Sniper Agent determines order routing (deterministic).
        """
        logger.info(f"Initiating AI Trading Council for {symbol} at ${price}...")

        # Step 0: Dual-Horizon Retrospective Memory Ingestion
        try:
            retro_res = await self.db.get_formatted_retrospective_context(symbol=symbol)
            retro_context = retro_res if isinstance(retro_res, str) else ""
        except Exception as ex:
            logger.warning(f"Failed to fetch retrospective memory context: {ex}")
            retro_context = ""

        # Step 1: Macro & Sentiment Agent (Deterministic)
        ema_dist_pct = ((price - ema_200) / ema_200 * 100.0) if ema_200 > 0 else None
        macro_res = await self.macro_agent.evaluate_regime(
            symbol=symbol,
            price_24h_change_pct=price_24h_change_pct,
            funding_rate=funding_rate,
            news_summary=news_summary,
            ema_dist_pct=ema_dist_pct,
        )
        macro_regime = macro_res["regime"]

        # Step 2: Quant & SMC Strategy Agent (with Retrospective Context & Directional SMC)
        tick_sz = None
        quant_extra_kwargs: Dict[str, Any] = {}
        if is_asia is not None:
            quant_extra_kwargs["is_asia"] = is_asia
        if symbol_spec is not None:
            tick_sz = getattr(symbol_spec, "tick_size", None) if not isinstance(symbol_spec, dict) else symbol_spec.get("tick_size")
            if tick_sz:
                quant_extra_kwargs["tick_size"] = tick_sz
        if self.max_sl_pct is not None:
            quant_extra_kwargs["max_sl_pct"] = self.max_sl_pct
        if bullish_fvg is not None:
            quant_extra_kwargs["bullish_fvg"] = bullish_fvg
        if bearish_fvg is not None:
            quant_extra_kwargs["bearish_fvg"] = bearish_fvg
        if bullish_ob is not None:
            quant_extra_kwargs["bullish_ob"] = bullish_ob
        if bearish_ob is not None:
            quant_extra_kwargs["bearish_ob"] = bearish_ob

        quant_res = await self.quant_agent.analyze_setup(
            symbol=symbol,
            price=price,
            ema_200=ema_200,
            rsi=rsi,
            volume=volume,
            vol_sma=vol_sma,
            atr=atr,
            fvg_detected=fvg_detected,
            order_block_detected=order_block_detected,
            macro_regime=macro_regime,
            retrospective_context=retro_context,
            **quant_extra_kwargs
        )
        action = quant_res["action"]

        # If quant is neutral, no trade proposed
        if action == "NEUTRAL":
            deliberation = {
                "decision": "VETO",
                "consensus": False,
                "symbol": symbol,
                "macro_regime": macro_regime,
                "quant_signal": "NEUTRAL",
                "risk_decision": "VETO",
                "risk_reason": "No actionable signal from Quant Strategist",
                "optimal_order_type": "NONE",
                "recommended_qty": 0.0,
                "recommended_leverage": self.leverage,
                "retrospective_memory": retro_context,
                "details": {
                    "macro": macro_res,
                    "quant": quant_res,
                    "retrospective_memory": retro_context
                }
            }
            self.last_deliberation = deliberation
            await self.event_bus.emit("agent_deliberation", deliberation)
            return deliberation

        # Step 3: Risk Veto Agent (with Retrospective Context & Consecutive Loss Breaker)
        consecutive_losses = 0
        time_since_last_loss = None
        try:
            if hasattr(self.db, "get_recent_consecutive_losses"):
                loss_res = self.db.get_recent_consecutive_losses()
                import inspect
                loss_info = await loss_res if inspect.isawaitable(loss_res) else loss_res
                if isinstance(loss_info, dict):
                    consecutive_losses = int(loss_info.get("consecutive_losses") or 0)
                    if loss_info.get("last_loss_time"):
                        import time as t_mod
                        time_since_last_loss = t_mod.time() - float(loss_info["last_loss_time"])
        except Exception as ex:
            logger.warning(f"Could not retrieve consecutive loss metrics: {ex}")

        confluence_dict = {
            "atr_buffered": True,
            "fvg_detected": fvg_detected,
            "order_block_detected": order_block_detected,
            "ema_200_aligned": (price > ema_200 and action == "LONG") or (price < ema_200 and action == "SHORT"),
            "rsi": rsi
        }

        risk_extra_kwargs: Dict[str, Any] = {}
        if symbol_spec is not None:
            risk_extra_kwargs["symbol_spec"] = symbol_spec
        if is_asia is not None:
            risk_extra_kwargs["is_asia"] = is_asia

        risk_res = await self.risk_agent.evaluate_trade(
            symbol=symbol,
            action=action,
            entry_price=quant_res["entry_price"],
            stop_loss=quant_res["stop_loss"],
            take_profit=quant_res["take_profit"],
            rr_ratio=quant_res["rr_ratio"],
            total_equity=total_equity,
            daily_drawdown_pct=daily_drawdown_pct,
            open_positions_count=open_positions_count,
            macro_regime=macro_regime,
            retrospective_context=retro_context,
            consecutive_losses=consecutive_losses,
            time_since_last_loss=time_since_last_loss,
            quant_reasoning=quant_res.get("reasoning", ""),
            setup_confluence=confluence_dict,
            **risk_extra_kwargs
        )

        risk_decision = risk_res["decision"]
        is_approved = (risk_decision == "APPROVED")

        # Step 4: Execution Sniper Agent (if approved)
        order_type = "LIMIT"
        suggested_price = None
        max_slippage_pct = 0.05
        if is_approved:
            sniper_res = await self.sniper_agent.determine_execution_strategy(
                symbol=symbol,
                action=action,
                best_bid=best_bid,
                best_ask=best_ask,
                order_book_imbalance=order_book_imbalance,
                volatility_atr=atr,
                tick_size=tick_sz,
            )
            order_type = sniper_res["order_type"]
            suggested_price = sniper_res.get("suggested_price")
            max_slippage_pct = sniper_res.get("max_slippage_pct", 0.05)
        else:
            sniper_res = {"order_type": "NONE", "reason": "Trade vetoed by risk officer"}

        raw_thoughts = {
            "macro": macro_res,
            "quant": quant_res,
            "risk": risk_res,
            "sniper": sniper_res,
            "retrospective_memory": retro_context
        }

        # Step 5: Persist Deliberation to SQLite
        await self.db.log_agent_deliberation(
            symbol=symbol,
            proposed_action=action,
            price=price,
            macro_regime=macro_regime,
            quant_signal=action,
            risk_decision=risk_decision,
            risk_reason=risk_res.get("reason", ""),
            optimal_order_type=order_type,
            consensus=1 if is_approved else 0,
            raw_agent_thoughts=json.dumps(raw_thoughts)
        )

        recommended_leverage = risk_res.get("recommended_leverage", self.leverage)
        deliberation = {
            "decision": "APPROVED" if is_approved else "VETO",
            "consensus": is_approved,
            "symbol": symbol,
            "action": action,
            "entry_price": quant_res["entry_price"],
            "stop_loss": quant_res["stop_loss"],
            "take_profit": quant_res["take_profit"],
            "rr_ratio": quant_res["rr_ratio"],
            "recommended_qty": risk_res["recommended_qty"],
            "recommended_leverage": recommended_leverage,
            "optimal_order_type": order_type,
            "suggested_price": suggested_price,
            "max_slippage_pct": max_slippage_pct,
            "macro_regime": macro_regime,
            "quant_signal": action,
            "risk_decision": risk_decision,
            "risk_reason": risk_res.get("reason", ""),
            "retrospective_memory": retro_context,
            "details": raw_thoughts
        }
        self.last_deliberation = deliberation

        # Emit deliberation event on EventBus for WebSocket push
        await self.event_bus.emit("agent_deliberation", deliberation)

        logger.info(f"Council Consensus: {deliberation['decision']} on {action} {symbol} ({risk_res.get('reason')})")
        return deliberation
