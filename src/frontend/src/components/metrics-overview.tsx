"use client";

import React from "react";
import { Wallet, TrendingUp, TrendingDown, AlertOctagon, Activity } from "lucide-react";
import { formatMicroUsd } from "@/lib/formatters";

export { formatMicroUsd };

interface MetricsOverviewProps {
  totalEquity: number;
  dailyPnl: number;
  dailyDrawdownPct: number;
  uptimeSeconds: number;
  unrealizedPnl?: number;
  maxDrawdownPct?: number;
  availableBalance?: number;
  wsConnected?: boolean;
  wsLatencyMs?: number | null;
}

export const MetricsOverview: React.FC<MetricsOverviewProps> = ({
  totalEquity,
  dailyPnl,
  dailyDrawdownPct,
  uptimeSeconds,
  unrealizedPnl = 0.0,
  maxDrawdownPct = 0.04,
  availableBalance,
  wsConnected = true,
  wsLatencyMs = null,
}) => {
  const safeEquity = Number(totalEquity) || 0.0;
  const safeDailyPnl = Number(dailyPnl) || 0.0;
  const safeDrawdown = Number(dailyDrawdownPct) || 0.0;
  const safeUptime = Number(uptimeSeconds) || 0;
  const safeUnrealized = Number(unrealizedPnl) || 0.0;
  const isPnlPositive = safeDailyPnl >= 0;
  const drawdownPct = safeDrawdown * 100;
  const drawdownDisplay = drawdownPct.toFixed(2);
  const drawdownRatio = Math.min((safeDrawdown / maxDrawdownPct) * 100, 100);
  const maxDdDisplay = (maxDrawdownPct * 100).toFixed(2);
  const safetyBuffer = Math.max(0, (maxDrawdownPct * 100) - drawdownPct).toFixed(2);
  const marginUsagePct = safeEquity > 0 && availableBalance !== undefined && availableBalance >= 0
    ? Math.max(0, Math.min(100, ((safeEquity - Number(availableBalance)) / safeEquity) * 100))
    : 0;

  const formatCurrency = (val: number) => {
    const num = Number(val) || 0.0;
    if (num > 0 && num < 25) {
      return new Intl.NumberFormat("en-US", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 4,
      }).format(num);
    }
    return new Intl.NumberFormat("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(num);
  };

  const formatSignedMicroUsd = (val: number) => {
    const num = Number(val) || 0.0;
    const sign = num > 0 ? "+" : num < 0 ? "-" : "";
    return `${sign}$${formatMicroUsd(Math.abs(num))}`;
  };

  const formatUptime = (sec: number) => {
    const s = Number(sec) || 0;
    const hours = Math.floor(s / 3600);
    const mins = Math.floor((s % 3600) / 60);
    return `${hours}h ${mins}m`;
  };

  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
      {/* 1. Total Portfolio Equity */}
      <div className="bg-[#151821] border border-[#232733] hover:border-[#2f3545] rounded-xl p-3.5 flex flex-col justify-between transition-all h-[124px]">
        <div className="flex items-center justify-between text-slate-400 text-[10px] font-mono uppercase tracking-wider">
          <span>Portfolio Equity</span>
          <div className="p-1 bg-[#11131a] border border-[#232733] rounded">
            <Wallet className="h-3.5 w-3.5 text-slate-400" />
          </div>
        </div>
        <div className="text-xl sm:text-2xl font-mono font-bold text-slate-100 tabular-nums" suppressHydrationWarning>
          ${formatCurrency(safeEquity)}
        </div>
        <div className="text-[10px] text-slate-400 font-mono pt-2 border-t border-[#232733] flex items-center justify-between">
          <span>Binance USDⓈ-M</span>
          <span className="text-slate-300 font-medium px-1.5 py-0.5 bg-slate-800/60 border border-slate-700/50 rounded text-[9px] tabular-nums">
            MARGIN {marginUsagePct.toFixed(1)}%
          </span>
        </div>
      </div>

      {/* 2. Daily Realized PnL */}
      <div className="bg-[#151821] border border-[#232733] hover:border-[#2f3545] rounded-xl p-3.5 flex flex-col justify-between transition-all h-[124px]">
        <div className="flex items-center justify-between text-slate-400 text-[10px] font-mono uppercase tracking-wider">
          <span>Daily Realized PnL</span>
          <div className="p-1 bg-[#11131a] border border-[#232733] rounded">
            {isPnlPositive ? (
              <TrendingUp className="h-3.5 w-3.5 text-emerald-400/80" />
            ) : (
              <TrendingDown className="h-3.5 w-3.5 text-rose-400/80" />
            )}
          </div>
        </div>
        <div
          className={`text-xl sm:text-2xl font-mono font-bold tabular-nums ${
            isPnlPositive ? "text-emerald-400/90" : "text-rose-400/90"
          }`}
          suppressHydrationWarning
        >
          {isPnlPositive ? `+$${formatMicroUsd(Math.abs(safeDailyPnl))}` : `-$${formatMicroUsd(Math.abs(safeDailyPnl))}`}
        </div>
        <div className="text-[10px] text-slate-400 font-mono pt-2 border-t border-[#232733] flex items-center justify-between">
          <span>
            Floating:{" "}
            <span
              className={`tabular-nums ${
                safeUnrealized !== 0
                  ? safeUnrealized > 0
                    ? "text-emerald-400/80 font-medium"
                    : "text-rose-400/80 font-medium"
                  : "text-slate-400"
              }`}
            >
              {formatSignedMicroUsd(safeUnrealized)}
            </span>
          </span>
          <span
            className={`font-medium px-1.5 py-0.5 rounded text-[9px] ${
              isPnlPositive
                ? "bg-emerald-950/30 text-emerald-400/80 border border-emerald-900/40"
                : "bg-rose-950/30 text-rose-400/80 border border-rose-900/40"
            }`}
          >
            {isPnlPositive ? "PROFITABLE" : "DRAWDOWN"}
          </span>
        </div>
      </div>

      {/* 3. Daily Drawdown Gauge */}
      <div className="bg-[#151821] border border-[#232733] hover:border-[#2f3545] rounded-xl p-3.5 flex flex-col justify-between transition-all h-[124px]">
        <div className="flex items-center justify-between text-slate-400 text-[10px] font-mono uppercase tracking-wider">
          <span>Drawdown Gauge</span>
          <div className="p-1 bg-[#11131a] border border-[#232733] rounded">
            <AlertOctagon className="h-3.5 w-3.5 text-slate-400" />
          </div>
        </div>
        <div className="flex items-baseline justify-between font-mono">
          <div className="flex items-baseline space-x-1.5">
            <span className="text-xl sm:text-2xl font-bold text-slate-100 tabular-nums" suppressHydrationWarning>
              {drawdownDisplay}%
            </span>
            <span className="text-[10px] text-slate-500">/ {maxDdDisplay}% limit</span>
          </div>
          <span className="text-[9px] font-mono font-medium px-1.5 py-0.5 rounded bg-slate-800/60 text-slate-300 border border-slate-700/50 tabular-nums">
            +{safetyBuffer}% SAFE
          </span>
        </div>
        <div className="w-full bg-[#11131a] h-1.5 rounded-full overflow-hidden border border-[#232733]">
          <div
            className={`h-full transition-all duration-300 rounded-full ${
              drawdownRatio > 75 ? "bg-rose-500/70" : drawdownRatio > 40 ? "bg-amber-500/70" : "bg-emerald-500/70"
            }`}
            style={{ width: `${Math.max(drawdownRatio, 4)}%` }}
          />
        </div>
      </div>

      {/* 4. Engine Telemetry & Uptime */}
      <div className="bg-[#151821] border border-[#232733] hover:border-[#2f3545] rounded-xl p-3.5 flex flex-col justify-between transition-all h-[124px]">
        <div className="flex items-center justify-between text-slate-400 text-[10px] font-mono uppercase tracking-wider">
          <span>Engine Telemetry</span>
          <div className="p-1 bg-[#11131a] border border-[#232733] rounded">
            <Activity className="h-3.5 w-3.5 text-slate-400" />
          </div>
        </div>
        <div className="text-xl sm:text-2xl font-mono font-bold text-slate-100 tabular-nums" suppressHydrationWarning>
          {formatUptime(safeUptime)}
        </div>
        <div className="text-[10px] text-slate-400 font-mono pt-2 border-t border-[#232733] flex items-center justify-between">
          {wsConnected ? (
            <div className="flex items-center space-x-1.5 text-emerald-400/80">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500/70" />
              <span className="font-medium">EventBus Online</span>
            </div>
          ) : (
            <div className="flex items-center space-x-1.5 text-amber-400/80">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-500/70" />
              <span className="font-medium">WS Reconnecting</span>
            </div>
          )}
          <span className="text-slate-500 tabular-nums">
            {wsConnected ? `${wsLatencyMs !== null ? wsLatencyMs : 12}ms WS` : "REST Poll"}
          </span>
        </div>
      </div>
    </div>
  );
};
