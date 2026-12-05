import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env file
BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
load_dotenv(dotenv_path=BASE_DIR / ".env")

APP_NAME = "eTrade"
APP_SLUG = "etrade"
APP_TAGLINE = "Autonomous AI Crypto Trading Engine"
APP_VERSION = "1.0.0"
DEFAULT_DB_FILENAME = f"{APP_SLUG}.db"


class Config:
    def __init__(self):
        # Operational Mode (Binance USD-M Futures)
        self.TRADING_MODE = os.getenv("TRADING_MODE", "testnet").lower()
        self.SYMBOL = os.getenv("SYMBOL", "BTCUSDT").upper()
        self.TIMEFRAME = os.getenv("TIMEFRAME", "15m")
        self.MACRO_TIMEFRAME = os.getenv("MACRO_TIMEFRAME", "1h")

        # Network & Server (Zero-Trust Localhost)
        self.DASHBOARD_HOST = os.getenv("DASHBOARD_HOST", "127.0.0.1")
        self.DASHBOARD_PORT = int(os.getenv("DASHBOARD_PORT", "5000"))

        # Binance Futures API Credentials
        self.BINANCE_API_KEY = os.getenv("BINANCE_API_KEY", "")
        self.BINANCE_API_SECRET = os.getenv("BINANCE_API_SECRET", "")
        self.TESTNET_API_KEY = os.getenv("TESTNET_API_KEY", self.BINANCE_API_KEY)
        self.TESTNET_API_SECRET = os.getenv("TESTNET_API_SECRET", self.BINANCE_API_SECRET)

        # AI Council Configuration (Groq Cloud LPU + Deterministic Algorithmic Fallback)
        self.LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq").lower()
        self.GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
        self.GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
        self.GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b").strip()
        self.GROQ_TIMEOUT_SECONDS = float(os.getenv("GROQ_TIMEOUT_SECONDS", "5.0"))
        self.AI_MODE = os.getenv("AI_MODE", "agentic").lower()

        # Quantitative & Risk Parameters ($10-$150 Micro-to-Small Capital Alignment)
        self.RISK_PER_TRADE_PCT = float(os.getenv("RISK_PER_TRADE_PCT", "0.015"))  # 1.5% risk per trade
        self.MAX_RISK_PER_TRADE_USDT = float(os.getenv("MAX_RISK_PER_TRADE_USDT", "35.0"))  # Absolute dollar cap (BR-023)
        self.MIN_SL_PCT = float(os.getenv("MIN_SL_PCT", "0.015"))  # Mandatory 1.5% SL floor (BR-022)
        self.MAX_SL_PCT = float(os.getenv("MAX_SL_PCT", "0.030"))  # Volatility ceiling for micro-capital (3.0% max SL)
        self.MAX_DAILY_DRAWDOWN_PCT = float(os.getenv("MAX_DAILY_DRAWDOWN_PCT", "0.04"))  # 4% killswitch (BR-002)
        self.MIN_RR_RATIO = float(os.getenv("MIN_RR_RATIO", "2.0"))  # 1:2 minimum RR (BR-003)
        self.LEVERAGE = int(os.getenv("LEVERAGE", "5"))
        self.DYNAMIC_LEVERAGE_ENABLED = os.getenv("DYNAMIC_LEVERAGE_ENABLED", "true").lower() in ("true", "1", "yes")
        self.MIN_LEVERAGE = int(os.getenv("MIN_LEVERAGE", "2"))
        self.MAX_LEVERAGE = int(os.getenv("MAX_LEVERAGE", "5"))  # Strictly capped at 5x (BR-022)
        self.LEVERAGE_SAFETY_BUFFER = float(os.getenv("LEVERAGE_SAFETY_BUFFER", "0.075"))

        # Evaluation Frequency & Anti-Overtrading Controls
        self.EVAL_ON_CANDLE_CLOSE_ONLY = os.getenv("EVAL_ON_CANDLE_CLOSE_ONLY", "true").lower() in ("true", "1", "yes")
        self.EVAL_MIN_COOLDOWN_SECONDS = float(os.getenv("EVAL_MIN_COOLDOWN_SECONDS", "60.0"))
        self.POST_TRADE_COOLDOWN_SECONDS = float(os.getenv("POST_TRADE_COOLDOWN_SECONDS", "1800.0"))  # 30-min buffer (BR-017)
        self.CONSECUTIVE_LOSS_LIMIT = int(os.getenv("CONSECUTIVE_LOSS_LIMIT", "2"))
        self.CONSECUTIVE_LOSS_PAUSE_SECONDS = float(os.getenv("CONSECUTIVE_LOSS_PAUSE_SECONDS", "7200.0"))

        # Dynamic Capital-Aware Auto-Pair Selection
        self.AUTO_PAIR_SELECTION = os.getenv("AUTO_PAIR_SELECTION", "true").lower() in ("true", "1", "yes")
        self.BTC_MIN_EQUITY_THRESHOLD = float(os.getenv("BTC_MIN_EQUITY_THRESHOLD", "300.0"))

        # Dynamic Profit Protection & ATR Trailing Stop (BR-015, TR-033)
        self.TRAILING_STOP_ENABLED = os.getenv("TRAILING_STOP_ENABLED", "true").lower() in ("true", "1", "yes")
        self.BREAKEVEN_R_MULT = float(os.getenv("BREAKEVEN_R_MULT", "0.85"))  # Move SL to entry + fee buffer at +0.85R
        self.TRAILING_STOP_R_MULT = float(os.getenv("TRAILING_STOP_R_MULT", "1.5"))  # Engage trailing stop at +1.5R
        self.TRAILING_STOP_ATR_MULT = float(os.getenv("TRAILING_STOP_ATR_MULT", "1.2"))  # Trail 1.2x ATR behind peak

        # Stagnation Exit & Holding Runway (BR-019, TR-033)
        self.STAGNATION_EXIT_ENABLED = os.getenv("STAGNATION_EXIT_ENABLED", "true").lower() in ("true", "1", "yes")
        self.MAX_HOLDING_HOURS = float(os.getenv("MAX_HOLDING_HOURS", "6.0"))
        self.MAX_HOLDING_HOURS_ETH = float(os.getenv("MAX_HOLDING_HOURS_ETH", "3.0"))
        self.MAX_ABSOLUTE_HOLDING_HOURS = float(os.getenv("MAX_ABSOLUTE_HOLDING_HOURS", "16.0"))
        self.STAGNATION_MIN_PROFIT_R = float(os.getenv("STAGNATION_MIN_PROFIT_R", "0.75"))
        self.ADVERSE_STAGNATION_HOURS = float(os.getenv("ADVERSE_STAGNATION_HOURS", "4.0"))
        self.ADVERSE_STAGNATION_MAX_LOSS_R = float(os.getenv("ADVERSE_STAGNATION_MAX_LOSS_R", "-0.40"))

        # Multi-Pair Watchlist & All-Perp Dynamic Funnel (BR-014 / TR-036)
        raw_watchlist = os.getenv("WATCHLIST", "BTCUSDT,ETHUSDT,SOLUSDT")
        self.WATCHLIST = [s.strip().upper() for s in raw_watchlist.split(",") if s.strip()]
        self.WATCHLIST_MODE = os.getenv("WATCHLIST_MODE", "ALL").upper()
        self.TOP_K_SCREEN_LIMIT = int(os.getenv("TOP_K_SCREEN_LIMIT", "12"))
        self.BINANCE_TESTNET = os.getenv("BINANCE_TESTNET", "false").lower() in ("true", "1", "yes")
        default_min_vol = "1000000.0" if self.BINANCE_TESTNET else "25000000.0"
        self.MIN_24H_QUOTE_VOLUME = float(os.getenv("MIN_24H_QUOTE_VOLUME", default_min_vol))
        self.MIN_LISTING_AGE_DAYS = int(os.getenv("MIN_LISTING_AGE_DAYS", "7"))

        # Macro-Regime Directional Alignment Gate (BR-020)
        self.MACRO_DIRECTIONAL_LOCK_ENABLED = os.getenv("MACRO_DIRECTIONAL_LOCK_ENABLED", "true").lower() in ("true", "1", "yes")

        # Asian Session Low-Liquidity Defense (BR-021)
        self.ASIAN_SESSION_DEFENSE_ENABLED = os.getenv("ASIAN_SESSION_DEFENSE_ENABLED", "true").lower() in ("true", "1", "yes")
        self.ASIAN_SESSION_RISK_MULTIPLIER = float(os.getenv("ASIAN_SESSION_RISK_MULTIPLIER", "0.5"))
        self.ASIAN_SESSION_CONFLUENCE_MIN = float(os.getenv("ASIAN_SESSION_CONFLUENCE_MIN", "60.0"))
        self.ASIAN_SESSION_ATR_MULT = float(os.getenv("ASIAN_SESSION_ATR_MULT", "2.5"))

        # Database Path
        default_db = BASE_DIR / "data" / DEFAULT_DB_FILENAME
        self.DB_PATH = os.getenv("DB_PATH", str(default_db))

        # Discord Webhook Notifier
        raw_webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
        if raw_webhook_url.endswith("/webhooks/test/123") or "your_webhook_id" in raw_webhook_url:
            raw_webhook_url = ""
        self.DISCORD_WEBHOOK_URL = raw_webhook_url
        self.DISCORD_ENABLED = os.getenv("DISCORD_ENABLED", "true").lower() in ("true", "1", "yes") and bool(self.DISCORD_WEBHOOK_URL)

    def get_max_holding_hours(self, symbol: str) -> float:
        """Returns the soft stagnation holding timeout in hours for a specific symbol (BR-019)."""
        if symbol and symbol.upper() == "ETHUSDT":
            return self.MAX_HOLDING_HOURS_ETH
        return self.MAX_HOLDING_HOURS

    @property
    def is_testnet(self) -> bool:
        return self.TRADING_MODE != "live"
