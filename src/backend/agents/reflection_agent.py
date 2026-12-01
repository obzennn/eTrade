import logging
import re
from datetime import datetime
from typing import Dict, Any, Optional
from src.backend.agents.llm_client import LLMClient
from src.backend.services.db_service import DBService

logger = logging.getLogger("ReflectionAuditAgent")


class ReflectionAuditAgent:
    """Agent responsible for post-trade retrospective analysis, self-tuning, and memory accumulation."""

    def __init__(self, client: LLMClient, db_service: DBService):
        self.client = client
        self.db_service = db_service
        self.name = "ReflectionAuditAgent"
        self.role = "Post-Trade Auditor & Continuous Learner"
        self.status = "IDLE"
        self.last_action = "Awaiting trade closure"
        self.last_output = "IDLE"
        self.last_reflection: Optional[Dict[str, Any]] = None

    async def initialize_from_history(self):
        """Loads the most recent reflection or audits any unaudited closed trades on startup."""
        try:
            # 1. Catch up on any unaudited closed trades (e.g. from self-healing, crash, or previous session)
            if hasattr(self.db_service, "get_unaudited_closed_trades"):
                unaudited = await self.db_service.get_unaudited_closed_trades(limit=5)
                if unaudited:
                    logger.info(f"Found {len(unaudited)} unaudited closed trades. Running catch-up post-mortem audits...")
                    for t in unaudited:
                        t_id = int(t["id"])
                        sym = str(t.get("symbol", "BTCUSDT"))
                        side = str(t.get("side", "LONG"))
                        ep = float(t.get("entry_price") or 0.0)
                        xp = float(t.get("exit_price") or ep)
                        pnl = float(t.get("realized_pnl") or 0.0)

                        # Calculate holding_time_minutes dynamically from exit_time and entry_time/created_at
                        holding_time_minutes = 15.0
                        try:
                            exit_time_val = t.get("exit_time")
                            entry_time_val = t.get("entry_time") or t.get("created_at")
                            if exit_time_val and entry_time_val:
                                if isinstance(exit_time_val, (int, float)) and isinstance(entry_time_val, (int, float)):
                                    diff_s = abs(exit_time_val - entry_time_val)
                                    if diff_s > 1e11:
                                        diff_s /= 1000.0
                                    holding_time_minutes = max(1.0, round(diff_s / 60.0, 1))
                                else:
                                    s_exit = str(exit_time_val).replace("Z", "+00:00")
                                    s_entry = str(entry_time_val).replace("Z", "+00:00")
                                    dt_exit = datetime.fromisoformat(s_exit)
                                    dt_entry = datetime.fromisoformat(s_entry)
                                    diff_min = abs((dt_exit - dt_entry).total_seconds()) / 60.0
                                    holding_time_minutes = max(1.0, round(diff_min, 1))
                        except Exception:
                            holding_time_minutes = 15.0

                        await self.reflect_on_trade(
                            trade_id=t_id,
                            symbol=sym,
                            side=side,
                            entry_price=ep,
                            exit_price=xp,
                            realized_pnl=pnl,
                            holding_time_minutes=holding_time_minutes,
                            original_reasoning="Historical Trade Catch-Up Audit",
                            stop_loss=float(t.get("stop_loss") or 0.0) or None,
                            take_profit=float(t.get("take_profit") or 0.0) or None,
                            trailing_stop=float(t.get("trailing_stop") or 0.0) or None
                        )

            # 2. Hydrate agent state from the latest reflection
            recent = await self.db_service.get_latest_reflections(limit=1)
            if recent and len(recent) > 0:
                last = recent[0]
                last["strategy_adjustments"] = self.sanitize_strategy_adjustments(
                    last.get("strategy_adjustments", "")
                )
                trade_id = last.get("trade_id", 0)
                pnl = float(last.get("realized_pnl", 0.0))
                outcome = "WIN" if pnl > 0.001 else ("LOSS" if pnl < -0.001 else "BREAKEVEN")
                pnl_str = f"+${pnl:.2f}" if pnl >= 0 else f"-${abs(pnl):.2f}"
                
                self.status = "ACTIVE"
                self.last_action = f"Audited Trade #{trade_id} ({outcome})"
                self.last_output = f"{outcome} ({pnl_str})"
                self.last_reflection = last
                logger.info(f"ReflectionAuditAgent hydrated from DB history: Trade #{trade_id} ({outcome} {pnl_str})")
        except Exception as e:
            logger.warning(f"Could not hydrate ReflectionAuditAgent from DB: {e}")

    @staticmethod
    def sanitize_strategy_adjustments(adj: str) -> str:
        """
        Sanitizes retrospective strategy adjustments to prevent hallucinating sub-1.5% SL,
        leverage > 5x, or unmeasured external timeframe filters, and normalizes Unicode hyphens
        to protect downstream Quant/Risk agent prompts from poisoning (TR-029 / TR-030).
        """
        if not adj or not isinstance(adj, str):
            return "Maintain current baseline confluence and risk filters."
        
        normalized_adj = (
            adj.replace("\u2010", "-")
            .replace("\u2011", "-")
            .replace("\u2012", "-")
            .replace("\u2013", "-")
            .replace("\u2014", "-")
            .replace("\u2212", "-")
        )
        lower_adj = normalized_adj.lower()
        
        # Check for toxic stop-loss tightening or external timeframe gate suggestions (violates BR-022 / TR-028)
        sl_toxic_patterns = [
            "tighten stop", "tighten the stop", "reduce stop", "tighter stop",
            "smaller stop", "stop-loss to 0.5%", "stop-loss to 1%", "0.5% stop",
            "1% stop", "tightening atr multiplier",
            "4-hour ema", "4h ema", "4-hour", "4h ", "higher-timeframe",
            "5-minute", "5m rsi", "30 minutes", "5 minutes",
            "tighter trailing", "no stop-loss", "implement a hard stop-loss"
        ]
        sub_floor_regex = re.compile(
            r"(\b0\.\d+\s*%|\b1(?:\.[0-4]+)?\s*%\s*(?:stop|sl|below|above|against|move|threshold|trailing)|(?:stop(?:-loss)?|sl|trailing)[^.;]{0,35}\b(?:0\.\d+|1(?:\.[0-4]+)?)\s*%)",
            re.IGNORECASE
        )
        if any(p in lower_adj for p in sl_toxic_patterns) or sub_floor_regex.search(lower_adj):
            logger.info("Sanitized toxic stop-loss tightening or external timeframe recommendation in reflection to preserve BR-022 floor.")
            return "Require stronger SMC order block confirmation and wait for liquidity sweep before entry (preserving BR-022 >=1.5% SL floor)."
            
        # Check for leverage increase suggestions (violates BR-022 <= 5x leverage ceiling)
        if any(p in lower_adj for p in ["increase leverage", "higher leverage", "8x", "10x"]):
            return "Maintain safe leverage <= 5x to prevent asymmetric payoff degradation (BR-022 compliance)."
            
        return normalized_adj.strip()

    async def reflect_on_trade(
        self,
        trade_id: int,
        symbol: str,
        side: str,
        entry_price: float,
        exit_price: float,
        realized_pnl: float,
        holding_time_minutes: float,
        original_reasoning: str,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
        trailing_stop: Optional[float] = None,
        exit_reason: str = ""
    ) -> Dict[str, Any]:
        """
        Conducts post-mortem analysis on completed trade and saves reflection to SQLite.
        Strictly locks outcome to ground-truth mathematical PnL to prevent AI hallucination.
        """
        # Ground-truth mathematical classification (AI cannot hallucinate a loss into a win)
        definitive_outcome = "WIN" if realized_pnl > 0.001 else ("LOSS" if realized_pnl < -0.001 else "BREAKEVEN")

        self.status = "ACTIVE"
        self.last_action = f"Auditing Trade #{trade_id} ({symbol})"
        self.last_output = f"Auditing {definitive_outcome}..."

        system_prompt = f"""
        You are a Senior Quantitative Trading Performance Auditor.
        Review a completed crypto futures trade and provide an honest, objective post-mortem.
        The ground truth mathematical outcome is: {definitive_outcome} ({'+' if realized_pnl > 0 else ''}${realized_pnl:.2f} USDT).
        Respond ONLY with a JSON object in this exact schema:
        {{
            "outcome": "{definitive_outcome}",
            "reflection_notes": "2-sentence objective analysis of why this {definitive_outcome} occurred",
            "strategy_adjustments": "1 concrete adjustment to parameters, filters, or indicators"
        }}
        """

        if definitive_outcome == "LOSS":
            directive = f"""
            CRITICAL AUDIT DIRECTIVE:
            - THIS TRADE IS A LOSS (-${abs(realized_pnl):.2f} USDT).
            - DO NOT describe this trade as profitable or successful.
            - Analyze what went wrong: did price hit Stop Loss? Was the entry premature or counter-trend?
            - Provide concrete recommendations to prevent similar losses in the future.
            """
        elif definitive_outcome == "WIN":
            directive = f"""
            CRITICAL AUDIT DIRECTIVE:
            - THIS TRADE IS A WIN (+${realized_pnl:.2f} USDT).
            - Analyze why this setup succeeded and whether the take profit was optimal.
            """
        else:
            directive = f"""
            CRITICAL AUDIT DIRECTIVE:
            - THIS TRADE WAS BREAKEVEN ($0.00 USDT).
            - Analyze why momentum stalled before reaching primary targets.
            """

        bracket_info = ""
        if stop_loss or take_profit or trailing_stop or exit_reason:
            bracket_info = (
                f"Active Protective Brackets: Stop Loss=${stop_loss or 0.0:.4f} | "
                f"Take Profit=${take_profit or 0.0:.4f} | Trailing Stop=${trailing_stop or 0.0:.4f} | "
                f"Exit Mechanism={exit_reason or 'Protective Bracket/Market'}\n        "
            )

        prompt = f"""
        Trade ID: #{trade_id}
        Symbol: {symbol} | Side: {side.upper()}
        Definitive Mathematical Outcome: {definitive_outcome}
        Entry Price: ${entry_price:.4f} | Exit Price: ${exit_price:.4f}
        {bracket_info}Net Realized PnL: {'+' if realized_pnl > 0 else ''}${realized_pnl:.2f} USDT
        Holding Time: {holding_time_minutes:.1f} minutes
        Original Setup Rationale: {original_reasoning}

        {directive}

        NOTE: All trades execute with mandatory >=1.5% Stop Loss and >=2.0 RR Take Profit brackets (BR-022). Never recommend sub-1.5% stops or external timeframes outside 15m.
        Respond strictly with a valid JSON object format only.
        """

        try:
            res = await self.client.generate_json(prompt, system_prompt) if self.client is not None else None
        except Exception as e:
            logger.warning(f"LLM call error in reflect_on_trade: {e}")
            res = None

        outcome = definitive_outcome
        if res and "reflection_notes" in res:
            reflection_notes = str(res["reflection_notes"]).strip()
            adjustments = str(res.get("strategy_adjustments", "Maintain current baseline.")).strip()

            # Anti-Hallucination Guard: Prevent AI from calling a loss a profit
            if definitive_outcome == "LOSS":
                hallucination_phrases = ["resulting in a profit", "positive realized pnl", "successful trade", "profitable exit"]
                if any(phrase in reflection_notes.lower() for phrase in hallucination_phrases):
                    logger.warning(f"Detected hallucinated profit narrative for loss trade #{trade_id}. Applying factual correction.")
                    reflection_notes = f"Trade #{trade_id} stopped out with loss of -${abs(realized_pnl):.2f} USDT due to adverse market volatility. Setup thesis invalidated."
                    adjustments = "Require stronger SMC order block confirmation and wait for liquidity sweep before entry (preserving BR-022 >=1.5% SL floor)."
        else:
            # Algorithmic fallback
            if definitive_outcome == "WIN":
                reflection_notes = f"Trade #{trade_id} exited profitably (+${realized_pnl:.2f} USDT). Technical momentum and setup thesis confirmed."
                adjustments = "Maintain current momentum and SMC confluence rules."
            elif definitive_outcome == "LOSS":
                reflection_notes = f"Trade #{trade_id} stopped out with loss of -${abs(realized_pnl):.2f} USDT. Market encountered adverse price movement against position."
                adjustments = "Require stronger SMC order block confirmation and wait for liquidity sweep before entry (preserving BR-022 >=1.5% SL floor)."
            else:
                reflection_notes = f"Trade #{trade_id} exited at breakeven ($0.00 USDT). Capital preserved."
                adjustments = "Evaluate if breakeven trigger was placed too aggressively."

        # TR-029: Apply Output Sanitizer to strategy_adjustments before saving & propagating
        adjustments = self.sanitize_strategy_adjustments(adjustments)

        # Persist to database
        try:
            await self.db_service.record_agent_reflection(
                trade_id=trade_id,
                symbol=symbol,
                realized_pnl=realized_pnl,
                reflection_notes=reflection_notes,
                strategy_adjustments=adjustments
            )
        except Exception as e:
            logger.error(f"Failed to record agent reflection in DB: {e}")

        pnl_str = f"+${realized_pnl:.2f}" if realized_pnl >= 0 else f"-${abs(realized_pnl):.2f}"
        self.status = "ACTIVE"
        self.last_action = f"Audited Trade #{trade_id} ({outcome})"
        self.last_output = f"{outcome} ({pnl_str})"
        self.last_reflection = {
            "trade_id": trade_id,
            "outcome": outcome,
            "realized_pnl": realized_pnl,
            "reflection_notes": reflection_notes,
            "strategy_adjustments": adjustments
        }

        logger.info(f"Agent Reflection saved for Trade #{trade_id} ({outcome}): {reflection_notes}")
        return self.last_reflection

