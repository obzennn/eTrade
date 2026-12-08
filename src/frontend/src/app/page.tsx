"use client";

import React, { useState, useCallback } from "react";
import { Navbar } from "@/components/navbar";
import { MetricsOverview } from "@/components/metrics-overview";
import { AgentCouncil } from "@/components/agent-council";
import { TerminalWorkspace } from "@/components/terminal-workspace";
import { ErrorBoundary } from "@/components/error-boundary";
import { BacktestResult, ScreeningReport } from "@/lib/formatters";
import { useTradingStream } from "@/hooks/use-trading-stream";
import { AlertOctagon, Clock, CheckCircle2, AlertTriangle, X } from "lucide-react";

interface ToastNotification {
  id: number;
  type: "success" | "warning" | "error";
  message: string;
}

export default function DashboardPage() {
  const [tradeSymbolFilter, setTradeSymbolFilter] = useState<string>("ALL");
  const [isDiscordTesting, setIsDiscordTesting] = useState(false);
  const [isPanicLoading, setIsPanicLoading] = useState(false);
  const [confirmingPanic, setConfirmingPanic] = useState(false);
  const [isScreeningLoading, setIsScreeningLoading] = useState(false);
  const [isResettingKillswitch, setIsResettingKillswitch] = useState(false);
  const [confirmingKillswitchReset, setConfirmingKillswitchReset] = useState(false);
  const [isResettingCircuitBreaker, setIsResettingCircuitBreaker] = useState(false);
  const [toast, setToast] = useState<ToastNotification | null>(null);

  const [backtestDays, setBacktestDays] = useState(14);
  const [backtestSymbol, setBacktestSymbol] = useState("SOLUSDT");
  const [backtestInitialEquity, setBacktestInitialEquity] = useState(100);
  const [backtestResult, setBacktestResult] = useState<BacktestResult | null>(null);
  const [backtestLoading, setBacktestLoading] = useState(false);

  const showToast = useCallback((type: "success" | "warning" | "error", message: string) => {
    const id = Date.now();
    setToast({ id, type, message });
    setTimeout(() => {
      setToast((prev) => (prev?.id === id ? null : prev));
    }, 5000);
  }, []);

  const {
    status,
    agents,
    lastDeliberation,
    screeningData,
    setScreeningData,
    positions,
    trades,
    tradeAudit,
    reflections,
    llmConnected,
    activeModel,
    discordConfigured,
    wsConnected,
    wsLatencyMs,
    fetchData,
    requestWithFallback,
  } = useTradingStream(showToast);

  const extractApiError = useCallback((data: Record<string, unknown> | null, fallback: string) => {
    const errObj = data?.error as { message?: unknown } | undefined;
    if (errObj && typeof errObj.message === "string" && errObj.message.trim()) {
      return errObj.message;
    }
    if (typeof data?.detail === "string" && data.detail.trim()) {
      return data.detail;
    }
    return fallback;
  }, []);

  const handleResetKillswitch = async () => {
    if (!confirmingKillswitchReset) {
      setConfirmingKillswitchReset(true);
      return;
    }
    setConfirmingKillswitchReset(false);
    setIsResettingKillswitch(true);
    try {
      const res = await requestWithFallback("/bot/reset-killswitch", { method: "POST" });
      if (res.ok) {
        showToast("success", String(res.data?.message || "Killswitch reset successfully."));
        fetchData();
      } else {
        showToast("error", extractApiError(res.data, "Failed to reset killswitch."));
      }
    } catch {
      showToast("error", "Network error resetting killswitch.");
    } finally {
      setIsResettingKillswitch(false);
    }
  };

  const handleResetCircuitBreaker = async () => {
    setIsResettingCircuitBreaker(true);
    try {
      const res = await requestWithFallback("/bot/reset-circuit-breaker?probe=true", { method: "POST" });
      if (res.ok && res.data) {
        const isStillBanned = res.data.status === "warning" || res.data.is_banned === true;
        showToast(isStillBanned ? "warning" : "success", String(res.data.message || "Circuit breaker probed and reset."));
        fetchData();
      } else {
        showToast("error", extractApiError(res.data, "Failed to reset circuit breaker."));
      }
    } catch {
      showToast("error", "Network error resetting circuit breaker.");
    } finally {
      setIsResettingCircuitBreaker(false);
    }
  };

  const handlePanic = async () => {
    if (!confirmingPanic) {
      setConfirmingPanic(true);
      return;
    }
    setConfirmingPanic(false);
    setIsPanicLoading(true);
    try {
      const res = await requestWithFallback("/panic", { method: "POST" });
      if (res.ok) {
        showToast("warning", String(res.data?.message || "Emergency panic executed!"));
        fetchData();
      } else {
        showToast("error", extractApiError(res.data, "Failed to execute emergency panic."));
      }
    } catch {
      showToast("error", "Failed to execute emergency panic.");
    } finally {
      setIsPanicLoading(false);
    }
  };

  const handleRunScreening = async () => {
    setIsScreeningLoading(true);
    try {
      const res = await requestWithFallback("/screening/run", { method: "POST" });
      if (res.ok && res.data) {
        setScreeningData(res.data as unknown as ScreeningReport);
        showToast("success", "All-perp market radar scan completed.");
      } else {
        showToast("error", "Error triggering market screening.");
      }
    } catch {
      showToast("error", "Error triggering market screening.");
    } finally {
      setIsScreeningLoading(false);
    }
  };

  const handleRunBacktest = async () => {
    setBacktestLoading(true);
    try {
      const targetSym = backtestSymbol === "ALL" ? status.active_symbol || "SOLUSDT" : backtestSymbol;
      const res = await requestWithFallback("/backtest/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          strategy: "SMC_Trend_v1",
          symbol: targetSym,
          days: backtestDays,
          initial_equity: backtestInitialEquity,
        }),
      });
      if (res.ok && res.data) {
        setBacktestResult(res.data as unknown as BacktestResult);
      } else {
        showToast("error", "Error running 15m OHLCV backtest.");
      }
    } catch {
      showToast("error", "Error running 15m OHLCV backtest.");
    } finally {
      setBacktestLoading(false);
    }
  };

  const handleClosePosition = async (symbol: string) => {
    try {
      const res = await requestWithFallback(`/positions/close?symbol=${encodeURIComponent(symbol)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol }),
      });
      if (res.ok) {
        showToast("success", String(res.data?.message || `Position ${symbol} closed successfully.`));
      } else {
        showToast("error", extractApiError(res.data, "Failed to close position."));
      }
      fetchData();
    } catch {
      showToast("error", "Network error closing position.");
    }
  };

  const handleTestDiscord = async () => {
    setIsDiscordTesting(true);
    try {
      const res = await requestWithFallback("/settings/discord/test", { method: "POST" });
      if (res.ok) {
        showToast("success", String(res.data?.message || "Test notification sent to Discord!"));
      } else {
        showToast("error", extractApiError(res.data, "Failed to send test notification."));
      }
    } catch {
      showToast("error", "Network error sending test notification.");
    } finally {
      setIsDiscordTesting(false);
    }
  };

  const formatBanUntil = (ts?: number | null) => {
    if (!ts) return "";
    const remSec = Math.max(0, Math.round(ts - Date.now() / 1000));
    if (remSec <= 0) return "";
    return ` (${Math.floor(remSec / 60)}m ${remSec % 60}s remaining)`;
  };

  return (
    <div className="min-h-screen bg-[#0c0d12] text-slate-200 pb-12">
      <Navbar
        tradingMode={status.trading_mode}
        symbol={status.active_symbol}
        autoPairSelection={status.auto_pair_selection}
        llmConnected={llmConnected}
        activeModel={activeModel}
        sessionInfo={status.session}
        discordConfigured={discordConfigured}
        onPanicClick={handlePanic}
        isPanicLoading={isPanicLoading}
        onTestDiscord={handleTestDiscord}
        isDiscordTesting={isDiscordTesting}
      />

      <main className="max-w-7xl mx-auto px-4 sm:px-6 py-4 space-y-3.5" suppressHydrationWarning>
        {toast && (
          <div
            className={`px-3.5 py-2.5 rounded-xl border flex items-center justify-between font-mono text-xs ${
              toast.type === "success"
                ? "bg-emerald-950/30 border-emerald-800/50 text-emerald-200"
                : toast.type === "warning"
                ? "bg-amber-950/30 border-amber-800/50 text-amber-200"
                : "bg-rose-950/30 border-rose-800/50 text-rose-200"
            }`}
          >
            <div className="flex items-center space-x-2.5">
              {toast.type === "success" ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
              ) : (
                <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0" />
              )}
              <span>{toast.message}</span>
            </div>
            <button onClick={() => setToast(null)} className="text-slate-400 hover:text-slate-200 ml-3" aria-label="Dismiss notification">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {confirmingPanic && (
          <div className="bg-rose-950/35 border border-rose-800/60 p-3.5 rounded-xl flex flex-col sm:flex-row sm:items-center justify-between font-mono text-xs gap-2">
            <div className="flex items-center space-x-3 text-rose-200">
              <AlertOctagon className="h-4 w-4 text-rose-400 shrink-0" />
              <span>
                <strong className="text-white">CONFIRM EMERGENCY KILLSWITCH:</strong> Cancel all open orders and liquidate all active positions immediately?
              </span>
            </div>
            <div className="flex items-center space-x-2 shrink-0">
              <button
                onClick={handlePanic}
                disabled={isPanicLoading}
                className="bg-rose-800 hover:bg-rose-700 text-white font-semibold px-3 py-1.5 rounded-lg text-[11px] border border-rose-600"
              >
                {isPanicLoading ? "LIQUIDATING..." : "CONFIRM LIQUIDATION"}
              </button>
              <button
                onClick={() => setConfirmingPanic(false)}
                className="bg-[#11131a] hover:bg-[#222634] text-slate-300 px-3 py-1.5 rounded-lg text-[11px] border border-[#232733]"
              >
                CANCEL
              </button>
            </div>
          </div>
        )}

        {status?.killswitch_active && (
          <div className="bg-rose-950/25 border border-rose-900/40 p-3.5 rounded-xl flex items-center justify-between font-mono text-xs">
            <div className="flex items-center space-x-3 text-rose-300/90">
              <AlertOctagon className="h-4 w-4 text-rose-400 shrink-0" />
              <span>
                <strong className="text-slate-100">HARD KILLSWITCH ACTIVE:</strong> Daily drawdown threshold reached. Automated trading is halted.
              </span>
            </div>
            {confirmingKillswitchReset ? (
              <div className="flex items-center space-x-1.5 ml-4 shrink-0">
                <button
                  onClick={handleResetKillswitch}
                  disabled={isResettingKillswitch}
                  className="bg-rose-800 hover:bg-rose-700 text-white font-semibold px-2.5 py-1.5 rounded-lg text-[11px] border border-rose-600"
                >
                  {isResettingKillswitch ? "RESETTING..." : "CONFIRM RESET"}
                </button>
                <button
                  onClick={() => setConfirmingKillswitchReset(false)}
                  className="bg-[#11131a] hover:bg-[#222634] text-slate-300 px-2 py-1.5 rounded-lg text-[11px] border border-[#232733]"
                >
                  CANCEL
                </button>
              </div>
            ) : (
              <button
                onClick={handleResetKillswitch}
                disabled={isResettingKillswitch}
                className="bg-rose-900/60 hover:bg-rose-800 text-rose-100 font-medium px-3 py-1.5 rounded-lg transition-colors disabled:opacity-50 whitespace-nowrap ml-4 text-[11px] border border-rose-700/50"
              >
                {isResettingKillswitch ? "RESETTING..." : "RESET KILLSWITCH"}
              </button>
            )}
          </div>
        )}

        {status?.rate_limit_banned && (
          <div className="bg-amber-950/25 border border-amber-900/40 p-3.5 rounded-xl flex items-center justify-between font-mono text-xs">
            <div className="flex items-center space-x-3 text-amber-300/90">
              <AlertOctagon className="h-4 w-4 text-amber-400 shrink-0" />
              <span>
                <strong className="text-slate-100">BINANCE RATE-LIMIT CIRCUIT BREAKER ACTIVE:</strong> Outbound REST calls paused{formatBanUntil(status.rate_limit_banned_until)}.
              </span>
            </div>
            <button
              onClick={handleResetCircuitBreaker}
              disabled={isResettingCircuitBreaker}
              className="bg-amber-900/60 hover:bg-amber-800 text-amber-100 font-medium px-3 py-1.5 rounded-lg transition-colors disabled:opacity-50 whitespace-nowrap ml-4 text-[11px] border border-amber-700/50"
            >
              {isResettingCircuitBreaker ? "PROBING..." : "PROBE & RESET BREAKER"}
            </button>
          </div>
        )}

        {(status?.post_trade_cooldown_remaining ?? 0) > 0 && (
          <div className="bg-[#11131a] border border-amber-900/40 px-3.5 py-2.5 rounded-xl flex items-center justify-between font-mono text-xs">
            <div className="flex items-center space-x-2.5 text-amber-300/90">
              <Clock className="h-4 w-4 text-amber-400 shrink-0" />
              <span>
                <strong className="text-slate-100">POST-TRADE ANTI-FOMO COOLDOWN (BR-017):</strong> Resting after trade exit to allow fresh market structure.
              </span>
            </div>
            <span className="text-[11px] font-semibold text-amber-300 bg-amber-950/30 border border-amber-900/40 px-2.5 py-0.5 rounded tabular-nums shrink-0 ml-3">
              {Math.floor((status.post_trade_cooldown_remaining || 0) / 60)}m{" "}
              {String((status.post_trade_cooldown_remaining || 0) % 60).padStart(2, "0")}s REMAINING
            </span>
          </div>
        )}

        <ErrorBoundary fallbackTitle="Metrics Overview Error">
          <MetricsOverview
            totalEquity={status.total_equity}
            dailyPnl={status.daily_pnl}
            dailyDrawdownPct={status.daily_drawdown_pct}
            uptimeSeconds={status.uptime_seconds}
            unrealizedPnl={status.unrealized_pnl ?? 0.0}
            availableBalance={status.available_balance}
            wsConnected={wsConnected}
            wsLatencyMs={wsLatencyMs}
          />
        </ErrorBoundary>

        <ErrorBoundary fallbackTitle="Agent Council Module Error">
          <AgentCouncil
            agents={agents}
            lastDecision={lastDeliberation?.decision}
            consensus={lastDeliberation?.consensus}
            deliberationReason={lastDeliberation?.reasoning || lastDeliberation?.risk_reason}
            postTradeCooldownRemaining={status.post_trade_cooldown_remaining}
          />
        </ErrorBoundary>

        <ErrorBoundary fallbackTitle="Terminal Workspace Error">
          <TerminalWorkspace
            screeningData={screeningData}
            onRefreshScreening={handleRunScreening}
            isScreeningLoading={isScreeningLoading}
            positions={positions}
            onClosePosition={handleClosePosition}
            trades={trades}
            tradeAudit={tradeAudit}
            tradeSymbolFilter={tradeSymbolFilter}
            onTradeSymbolFilterChange={setTradeSymbolFilter}
            reflections={reflections}
            backtestDays={backtestDays}
            setBacktestDays={setBacktestDays}
            backtestSymbol={backtestSymbol}
            setBacktestSymbol={setBacktestSymbol}
            backtestInitialEquity={backtestInitialEquity}
            setBacktestInitialEquity={setBacktestInitialEquity}
            backtestResult={backtestResult}
            backtestLoading={backtestLoading}
            onRunBacktest={handleRunBacktest}
            activeSymbol={status.active_symbol}
          />
        </ErrorBoundary>
      </main>
    </div>
  );
}
