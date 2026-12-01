from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field


# -----------------------------------------------------------------------------
# Standard Error Envelope (TR-003)
# -----------------------------------------------------------------------------
class ErrorDetail(BaseModel):
    field: Optional[str] = None
    issue: str


class StandardErrorBody(BaseModel):
    code: str
    message: str
    details: Optional[List[ErrorDetail]] = None


class StandardErrorResponse(BaseModel):
    error: StandardErrorBody


# -----------------------------------------------------------------------------
# System & Bot Status
# -----------------------------------------------------------------------------
class SystemStatusResponse(BaseModel):
    running: bool
    exchange_provider: Optional[str] = "binance"
    trading_mode: str
    active_symbol: str
    total_equity: float
    daily_pnl: float
    daily_drawdown_pct: float
    uptime_seconds: int
    available_balance: Optional[float] = None
    wallet_balance: Optional[float] = None
    peak_equity: Optional[float] = None
    day_start_equity: Optional[float] = None
    killswitch_active: Optional[bool] = False
    eval_mode: Optional[str] = None
    last_evaluated_candle_time: Optional[float] = None
    session: Optional[Dict[str, Any]] = None
    last_screen_time: Optional[float] = None
    unrealized_pnl: Optional[float] = 0.0
    post_trade_cooldown_remaining: Optional[int] = 0
    auto_pair_selection: Optional[bool] = True
    btc_min_equity_threshold: Optional[float] = 300.0
    rate_limit_banned: Optional[bool] = False
    rate_limit_banned_until: Optional[float] = None


class ResetKillswitchResponse(BaseModel):
    status: str
    message: str
    peak_equity: float
    current_equity: float
    killswitch_active: bool


class ResetCircuitBreakerResponse(BaseModel):
    status: str
    message: str
    is_banned: bool
    banned_until_utc: Optional[str] = None


class AgentInfo(BaseModel):
    name: str
    role: str
    status: str
    last_action: Optional[str] = None
    last_output: Optional[str] = None


class AgentCouncilStatusResponse(BaseModel):
    llm_connected: Optional[bool] = True
    active_model: str
    last_deliberation: Optional[Dict[str, Any]] = None
    agents: List[AgentInfo]


# -----------------------------------------------------------------------------
# Trade Evaluation & Council Consensus
# -----------------------------------------------------------------------------
class TradeEvaluationRequest(BaseModel):
    symbol: str = Field(..., pattern=r"^[A-Z0-9_-]{2,20}$")
    proposed_action: str = Field(..., description="LONG or SHORT")
    price: float
    rsi: float
    ema_200: float
    volume: float
    vol_sma: float
    atr: Optional[float] = None


class EvaluationDetails(BaseModel):
    macro_regime: str
    quant_signal: str
    risk_veto: str
    risk_reason: Optional[str] = None
    optimal_order_type: str = "LIMIT"


class TradeEvaluationResponse(BaseModel):
    decision: str  # APPROVED or VETO
    consensus: bool
    details: EvaluationDetails


# -----------------------------------------------------------------------------
# Positions & Trades
# -----------------------------------------------------------------------------
class PositionDTO(BaseModel):
    symbol: str
    side: str
    size: float
    entry_price: float
    mark_price: float
    unrealized_pnl: float
    leverage: int
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    trailing_stop: Optional[float] = None
    highest_price: Optional[float] = None
    entry_time: Optional[str] = None


class ClosePositionRequest(BaseModel):
    symbol: Optional[str] = None


class ClosePositionResponse(BaseModel):
    success: bool
    message: str
    closed_positions_count: int
    realized_pnl: float


class TradeDTO(BaseModel):
    id: int
    symbol: str
    side: str
    price: Optional[float] = None
    entry_price: Optional[float] = None
    exit_price: Optional[float] = None
    qty: float
    realized_pnl: Optional[float] = 0.0
    commission: Optional[float] = 0.0
    status: Optional[str] = "OPEN"
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    trailing_stop: Optional[float] = None
    highest_price: Optional[float] = None
    leverage: Optional[int] = 5
    timestamp: Optional[str] = None
    entry_time: Optional[str] = None
    exit_time: Optional[str] = None
    created_at: Optional[str] = None


class AgentReflectionDTO(BaseModel):
    id: int
    trade_id: int
    symbol: str
    side: Optional[str] = None
    entry_price: Optional[float] = None
    exit_price: Optional[float] = None
    realized_pnl: float
    reflection_notes: str
    strategy_adjustments: Optional[str] = None
    created_at: Optional[str] = None


class PaginatedTradesResponse(BaseModel):
    total: int
    page: int
    limit: int
    items: List[TradeDTO]


# -----------------------------------------------------------------------------
# Panic & Backtesting
# -----------------------------------------------------------------------------
class PanicResponse(BaseModel):
    success: bool
    message: str
    closed_positions_count: int
    cancelled_orders_count: int


class BacktestRequest(BaseModel):
    strategy: str = "SMC_Trend_v1"
    symbol: str = "SOLUSDT"
    days: int = 14
    initial_equity: float = 100.0


class EquityCurvePoint(BaseModel):
    index: int
    equity: float


class BacktestResponse(BaseModel):
    strategy: str
    symbol: Optional[str] = None
    days: Optional[int] = None
    initial_equity: Optional[float] = 100.0
    final_equity: Optional[float] = 100.0
    win_rate: float
    net_pnl: float
    total_trades: int
    max_drawdown: float
    profit_factor: Optional[float] = 0.0
    expectancy: Optional[float] = 0.0
    sharpe_ratio: Optional[float] = 0.0
    fees_paid: Optional[float] = 0.0
    equity_curve: Optional[List[EquityCurvePoint]] = None
    data_source: Optional[str] = "binance_klines"


class SymbolAuditSummary(BaseModel):
    symbol: str
    trades: int
    win_rate: float
    net_pnl: float


class TradeAuditResponse(BaseModel):
    total_trades: int
    wins: int
    losses: int
    breakevens: int
    win_rate: float
    net_pnl: float
    total_commission: float
    net_after_commission: float
    profit_factor: float
    payoff_ratio: float
    expectancy: float
    max_drawdown: float
    by_symbol: List[SymbolAuditSummary]
