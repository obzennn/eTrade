export interface SessionInfo {
  active_session?: string;
  hour_utc?: number;
  is_london?: boolean;
  is_asia?: boolean;
  is_asia_defense?: boolean;
  is_new_york?: boolean;
  is_london_open_prime?: boolean;
}

export interface ScreenedSymbol {
  symbol: string;
  price: number;
  change_24h_pct: number;
  rsi: number;
  ema_200: number;
  ema_status: string;
  atr: number;
  atr_pct?: number;
  rvol: number;
  fvg_detected: boolean;
  order_block_detected: boolean;
  confluence_score: number;
  bias: string;
  recommendation: string;
  capital_eligible?: boolean;
  capital_lock_reason?: string;
  min_notional?: number;
  step_size?: number;
  tick_size?: number;
  quote_volume_24h?: number;
}

export interface ScreeningReport {
  timestamp: number;
  session?: SessionInfo | null;
  total_screened?: number;
  total_universe_count?: number;
  capital_eligible_count?: number;
  deep_screened_count?: number;
  current_equity?: number;
  btc_min_equity_threshold?: number;
  actionable_setup_found?: boolean;
  items?: ScreenedSymbol[];
  best_setup?: ScreenedSymbol | null;
}

export interface Position {
  symbol: string;
  side: string;
  size: number;
  entry_price: number;
  mark_price: number;
  unrealized_pnl: number;
  leverage: number;
  stop_loss?: number | null;
  take_profit?: number | null;
  trailing_stop?: number | null;
  highest_price?: number | null;
  entry_time?: string | null;
}

export interface Trade {
  id: number;
  symbol: string;
  side: string;
  entry_price?: number | null;
  exit_price?: number | null;
  price?: number | null;
  qty: number;
  realized_pnl: number;
  commission?: number | null;
  status?: string | null;
  stop_loss?: number | null;
  take_profit?: number | null;
  trailing_stop?: number | null;
  highest_price?: number | null;
  leverage?: number | null;
  entry_time?: string | null;
  exit_time?: string | null;
  created_at?: string | null;
  timestamp?: string | null;
}

export interface AgentReflection {
  id: number;
  trade_id: number;
  symbol: string;
  realized_pnl: number;
  reflection_notes: string;
  strategy_adjustments?: string | null;
  created_at?: string | null;
  side?: string | null;
  entry_price?: number | null;
  exit_price?: number | null;
}

export interface EquityCurvePoint {
  index: number;
  equity: number;
}

export interface BacktestResult {
  strategy: string;
  symbol?: string;
  days?: number;
  initial_equity?: number;
  final_equity?: number;
  win_rate: number;
  net_pnl: number;
  total_trades: number;
  max_drawdown: number;
  profit_factor?: number;
  expectancy?: number;
  sharpe_ratio?: number;
  fees_paid?: number;
  equity_curve?: EquityCurvePoint[];
  data_source?: string;
}

export interface TradeAuditSummary {
  total_trades: number;
  wins: number;
  losses: number;
  breakevens: number;
  win_rate: number;
  net_pnl: number;
  total_commission: number;
  net_after_commission: number;
  profit_factor: number;
  payoff_ratio: number;
  expectancy: number;
  max_drawdown: number;
  by_symbol: Array<{ symbol: string; trades: number; win_rate: number; net_pnl: number }>;
}

export const formatMicroUsd = (val: number): string => {
  const num = Number(val) || 0.0;
  const abs = Math.abs(num);
  if (abs > 0 && abs < 0.01) return num.toFixed(4);
  if (abs >= 0.01 && abs < 1.0) {
    const fixed4 = Math.abs(num).toFixed(4).replace(/0+$/, "");
    const decPart = fixed4.split(".")[1] || "";
    const decimals = Math.max(3, Math.min(4, decPart.length));
    return num.toFixed(decimals);
  }
  return new Intl.NumberFormat("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num);
};

export const formatPrice = (p: number | null | undefined, tickSize?: number): string => {
  const num = Number(p);
  if (!num || isNaN(num)) return "0.00";
  if (tickSize && tickSize > 0) {
    const decimals = Math.max(0, Math.min(8, Math.round(-Math.log10(tickSize))));
    return num >= 1000
      ? num.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
      : num.toFixed(decimals);
  }
  const abs = Math.abs(num);
  if (abs < 0.0001) return num.toFixed(8);
  if (abs < 0.001) return num.toFixed(7);
  if (abs < 0.01) return num.toFixed(6);
  if (abs < 0.1) return num.toFixed(5);
  if (abs < 10.0) return num.toFixed(4);
  if (abs < 100.0) return num.toFixed(3);
  if (abs >= 1000) return num.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return num.toFixed(2);
};

export const formatSignedUsd = (val: number | null | undefined): string => {
  const num = Number(val) || 0.0;
  const sign = num > 0 ? "+" : num < 0 ? "-" : "";
  return `${sign}$${formatMicroUsd(Math.abs(num))}`;
};

export const formatHoldDuration = (entryTime?: string | null): string => {
  if (!entryTime) return "—";
  try {
    const clean = entryTime.includes("T") ? entryTime : entryTime.replace(" ", "T");
    const withTz = clean.endsWith("Z") || clean.includes("+") ? clean : `${clean}Z`;
    const ms = Date.now() - new Date(withTz).getTime();
    if (isNaN(ms) || ms < 0) return "Just now";
    const totalMins = Math.floor(ms / 60000);
    if (totalMins < 60) return `${totalMins}m`;
    const hours = Math.floor(totalMins / 60);
    const mins = totalMins % 60;
    return `${hours}h ${mins}m`;
  } catch {
    return "—";
  }
};

export const computePositionRiskMetrics = (pos: Position) => {
  const entry = Number(pos.entry_price) || 0;
  const mark = Number(pos.mark_price) || entry;
  const sl = Number(pos.stop_loss) || 0;
  const tp = Number(pos.take_profit) || 0;
  const trail = Number(pos.trailing_stop) || 0;
  const side = (pos.side || "LONG").toUpperCase();

  let initial1R = entry * 0.015;
  if (tp > 0 && Math.abs(tp - entry) > 0) {
    initial1R = Math.abs(tp - entry) / 2.0;
  } else if (sl > 0 && Math.abs(entry - sl) > entry * 0.004) {
    initial1R = Math.abs(entry - sl);
  }

  const gainDist = side === "LONG" ? mark - entry : entry - mark;
  const rMult = initial1R > 0 ? gainDist / initial1R : 0.0;

  const isBreakevenLocked =
    sl > 0 && ((side === "LONG" && sl >= entry) || (side === "SHORT" && sl <= entry));
  const isTrailingActive = trail > 0 || (isBreakevenLocked && rMult >= 1.5);

  let stage: "SL" | "BE" | "TRAIL" = "SL";
  let stageLabel = "1.5% SL FLOOR";
  let stageStyle = "bg-slate-800/60 text-slate-300 border-slate-700/50";
  if (isTrailingActive) {
    stage = "TRAIL";
    stageLabel = "1.5R TRAIL";
    stageStyle = "bg-emerald-950/40 text-emerald-300 border-emerald-800/60";
  } else if (isBreakevenLocked) {
    stage = "BE";
    stageLabel = "0.85R BE";
    stageStyle = "bg-amber-950/40 text-amber-300 border-amber-800/60";
  }

  return {
    rMult,
    activeStop: trail > 0 ? trail : sl,
    stage,
    stageLabel,
    stageStyle,
  };
};
