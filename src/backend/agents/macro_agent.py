import logging
from typing import Dict, Any, Optional
from src.backend.agents.llm_client import LLMClient

logger = logging.getLogger("MacroSentimentAgent")


class MacroSentimentAgent:
    """Deterministic multi-factor market regime analyst (0 LLM calls)."""

    def __init__(self, client: Optional[LLMClient] = None):
        self.client = client
        self.name = "MacroSentimentAgent"
        self.role = "Market Regime & Macro Analyst"

    async def evaluate_regime(
        self,
        symbol: str,
        price_24h_change_pct: float,
        funding_rate: float,
        news_summary: str = "",
        ema_dist_pct: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Deterministically classifies market regime (BULLISH, BEARISH, or VOLATILE_SIDEWAYS)
        from 24h momentum, funding rate positioning, and optional EMA200 distance.
        """
        score = 0.0
        reasons = []

        # 1. 24h price momentum
        if price_24h_change_pct >= 2.0:
            score += 0.45
            reasons.append(f"24h +{price_24h_change_pct:.2f}%")
        elif price_24h_change_pct <= -2.0:
            score -= 0.45
            reasons.append(f"24h {price_24h_change_pct:.2f}%")
        elif price_24h_change_pct >= 1.0:
            score += 0.25
        elif price_24h_change_pct <= -1.0:
            score -= 0.25

        # 2. Perpetual funding rate positioning (positive = longs paying shorts; extreme positive warns of crowding)
        if funding_rate >= 0.0001:
            score += 0.25
            reasons.append(f"funding {funding_rate:+.5f}")
        elif funding_rate <= -0.0001:
            score -= 0.25
            reasons.append(f"funding {funding_rate:+.5f}")

        # 3. Structural trend context relative to EMA200 (when provided)
        if ema_dist_pct is not None:
            if ema_dist_pct > 0.4:
                score += 0.30
                reasons.append(f"+{ema_dist_pct:.2f}% vs EMA200")
            elif ema_dist_pct < -0.4:
                score -= 0.30
                reasons.append(f"{ema_dist_pct:.2f}% vs EMA200")

        score = max(-1.0, min(1.0, round(score, 2)))

        if score >= 0.45 or (funding_rate > 0.0003 and price_24h_change_pct > 1.5):
            regime = "BULLISH"
        elif score <= -0.45 or (funding_rate < -0.0002 and price_24h_change_pct < -1.5):
            regime = "BEARISH"
        else:
            regime = "VOLATILE_SIDEWAYS"

        detail = ", ".join(reasons) if reasons else f"24h {price_24h_change_pct:+.2f}%, neutral positioning"
        return {
            "regime": regime,
            "sentiment_score": score,
            "reason": f"Deterministic macro regime ({detail})",
        }
