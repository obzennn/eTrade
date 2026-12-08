import logging
from typing import Dict, Any, Optional
from src.backend.agents.llm_client import LLMClient
from src.backend.utils.precision import quantize_to_tick

logger = logging.getLogger("ExecutionSniperAgent")


class ExecutionSniperAgent:
    """Deterministic microstructure router picking POST_ONLY, LIMIT, or MARKET (0 LLM calls)."""

    def __init__(self, client: Optional[LLMClient] = None):
        self.client = client
        self.name = "ExecutionSniperAgent"
        self.role = "Execution Sniper & Order Flow Specialist"

    async def determine_execution_strategy(
        self,
        symbol: str,
        action: str,
        best_bid: float,
        best_ask: float,
        order_book_imbalance: float,  # (bid_vol - ask_vol) / (bid_vol + ask_vol)
        volatility_atr: float,
        tick_size: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Deterministically selects POST_ONLY (GTX), LIMIT (GTC), or MARKET order
        based on live @bookTicker spread bps and Order Book Imbalance.
        """
        spread_bps = ((best_ask - best_bid) / best_bid) * 10000.0 if best_bid > 0 else 0.0
        action_up = action.upper()
        aligned_obi = order_book_imbalance if action_up == "LONG" else -order_book_imbalance
        inside_price = best_bid if action_up == "LONG" else best_ask

        has_valid_tick = bool(tick_size and float(tick_size) > 0)
        if has_valid_tick and inside_price > 0:
            suggested_price = quantize_to_tick(inside_price, tick_size)
        else:
            suggested_price = inside_price

        if spread_bps <= 2.0 and aligned_obi > 0.50:
            order_type = "MARKET"
            market_ref = best_ask if action_up == "LONG" else best_bid
            suggested_price = quantize_to_tick(market_ref, tick_size) if (has_valid_tick and market_ref > 0) else market_ref
            max_slippage = 0.08
            reason = f"Tight spread ({spread_bps:.2f} bps) with strong aligned OBI ({order_book_imbalance:+.2f}); taking liquidity via MARKET."
        elif spread_bps > 5.0:
            order_type = "POST_ONLY"
            max_slippage = 0.03
            reason = f"Wide spread ({spread_bps:.2f} bps); posting GTX POST_ONLY at inside quote to capture maker rebate."
        else:
            order_type = "LIMIT"
            max_slippage = 0.05
            reason = f"Balanced spread ({spread_bps:.2f} bps); placing GTC LIMIT at inside quote."

        return {
            "order_type": order_type,
            "suggested_price": suggested_price,
            "max_slippage_pct": max_slippage,
            "reason": reason,
        }
