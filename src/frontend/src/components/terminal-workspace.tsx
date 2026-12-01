"use client";

import React, { useState } from "react";
import { Compass, Layers, History, Play, RotateCw, Zap, ShieldCheck, Database, BarChart2, Brain } from "lucide-react";
import {
  AgentReflection,
  BacktestResult,
  formatPrice,
  formatSignedUsd,
  Position,
  ScreenedSymbol,
  ScreeningReport,
  Trade,
  TradeAuditSummary,
} from "@/lib/formatters";
import { MarketRadarTab } from "@/components/workspace/market-radar-tab";
import { ActivePositionsTab } from "@/components/workspace/active-positions-tab";
import { TradeLedgerTab } from "@/components/workspace/trade-ledger-tab";
import { ReflectionsTab } from "@/components/workspace/reflections-tab";
import { BacktestSimulatorTab } from "@/components/workspace/backtest-simulator-tab";

export type { ScreenedSymbol, ScreeningReport, Position, Trade, AgentReflection, BacktestResult };

interface TerminalWorkspaceProps {
  screeningData?: ScreeningReport | null;
  onRefreshScreening: () => void;
  isScreeningLoading: boolean;
  positions: Position[];
  onClosePosition?: (symbol: string) => Promise<void>;
  trades: Trade[];
  tradeAudit?: TradeAuditSummary | null;
  tradeSymbolFilter?: string;
  onTradeSymbolFilterChange?: (sym: string) => void;
  reflections?: AgentReflection[];
  backtestDays: number;
  setBacktestDays: (days: number) => void;
  backtestSymbol?: string;
  setBacktestSymbol?: (sym: string) => void;
  backtestInitialEquity: number;
  setBacktestInitialEquity: (eq: number) => void;
  backtestResult: BacktestResult | null;
  backtestLoading: boolean;
  onRunBacktest: () => void;
  activeSymbol: string;
}

export const TerminalWorkspace: React.FC<TerminalWorkspaceProps> = ({
  screeningData,
  onRefreshScreening,
  isScreeningLoading,
  positions,
  onClosePosition,
  trades,
  tradeAudit,
  tradeSymbolFilter = "ALL",
  onTradeSymbolFilterChange,
  reflections = [],
  backtestDays,
  setBacktestDays,
  backtestSymbol = "SOLUSDT",
  setBacktestSymbol,
  backtestInitialEquity,
  setBacktestInitialEquity,
  backtestResult,
  backtestLoading,
  onRunBacktest,
  activeSymbol,
}) => {
  const [activeTab, setActiveTab] = useState<"screener" | "positions" | "history" | "reflections" | "simulator">("screener");
  const userInteractedRef = React.useRef(false);

  React.useEffect(() => {
    if (positions.length > 0 && !userInteractedRef.current) {
      setActiveTab("positions");
    }
  }, [positions.length]);

  const screeningItems: ScreenedSymbol[] =
    screeningData?.items && screeningData.items.length > 0 ? screeningData.items : [];
  const session = screeningData?.session;

  const uniqueTradeSymbols = Array.from(
    new Set(["ALL", activeSymbol, ...trades.map((t) => t.symbol), ...screeningItems.map((s) => s.symbol)].filter(Boolean))
  );

  const selectTab = (tab: typeof activeTab) => {
    userInteractedRef.current = true;
    setActiveTab(tab);
  };

  return (
    <div className="bg-[#151821] border border-[#232733] rounded-xl overflow-hidden">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between px-4 py-2.5 bg-[#11131a] border-b border-[#232733] gap-2.5">
        <div className="flex items-center space-x-1.5 overflow-x-auto no-scrollbar">
          <button
            onClick={() => selectTab("screener")}
            className={`flex items-center space-x-2 px-3 py-1.5 rounded-lg text-xs font-mono font-medium transition-all ${
              activeTab === "screener"
                ? "bg-[#222634] text-slate-100 border border-slate-600/50"
                : "text-slate-400 hover:text-slate-200 hover:bg-[#151821]"
            }`}
          >
            <Compass className="h-3.5 w-3.5 text-slate-400" />
            <span>Market Radar</span>
            <span className="text-[10px] px-1.5 py-0.5 bg-[#11131a] rounded text-slate-400 font-mono tabular-nums">
              {screeningItems.length}
            </span>
          </button>

          <button
            onClick={() => selectTab("positions")}
            className={`flex items-center space-x-2 px-3 py-1.5 rounded-lg text-xs font-mono font-medium transition-all ${
              activeTab === "positions"
                ? "bg-[#222634] text-slate-100 border border-slate-600/50"
                : "text-slate-400 hover:text-slate-200 hover:bg-[#151821]"
            }`}
          >
            <Layers className="h-3.5 w-3.5 text-slate-400" />
            <span>Active Positions</span>
            <span
              className={`text-[10px] px-1.5 py-0.5 rounded font-mono font-medium tabular-nums ${
                positions.length > 0
                  ? "bg-emerald-950/40 text-emerald-400 border border-emerald-900/60 font-bold"
                  : "bg-[#11131a] text-slate-500"
              }`}
            >
              {positions.length} ACTIVE
            </span>
          </button>

          <button
            onClick={() => selectTab("history")}
            className={`flex items-center space-x-2 px-3 py-1.5 rounded-lg text-xs font-mono font-medium transition-all ${
              activeTab === "history"
                ? "bg-[#222634] text-slate-100 border border-slate-600/50"
                : "text-slate-400 hover:text-slate-200 hover:bg-[#151821]"
            }`}
          >
            <History className="h-3.5 w-3.5 text-slate-400" />
            <span>Trade Ledger</span>
            <span className="text-[10px] px-1.5 py-0.5 bg-[#11131a] rounded text-slate-400 font-mono tabular-nums">
              {trades.length}
            </span>
          </button>

          <button
            onClick={() => selectTab("reflections")}
            className={`flex items-center space-x-2 px-3 py-1.5 rounded-lg text-xs font-mono font-medium transition-all ${
              activeTab === "reflections"
                ? "bg-[#222634] text-slate-100 border border-slate-600/50"
                : "text-slate-400 hover:text-slate-200 hover:bg-[#151821]"
            }`}
          >
            <Brain className="h-3.5 w-3.5 text-slate-400" />
            <span>AI Reflections</span>
            <span className="text-[10px] px-1.5 py-0.5 bg-[#11131a] rounded text-slate-400 font-mono tabular-nums">
              {reflections.length}
            </span>
          </button>

          <button
            onClick={() => selectTab("simulator")}
            className={`flex items-center space-x-2 px-3 py-1.5 rounded-lg text-xs font-mono font-medium transition-all ${
              activeTab === "simulator"
                ? "bg-[#222634] text-slate-100 border border-slate-600/50"
                : "text-slate-400 hover:text-slate-200 hover:bg-[#151821]"
            }`}
          >
            <Play className="h-3.5 w-3.5 text-slate-400" />
            <span>OHLCV Backtester</span>
          </button>
        </div>

        <div className="flex items-center space-x-2 text-xs font-mono">
          {activeTab === "screener" && (
            <>
              {session?.is_london_open_prime && (
                <span className="hidden sm:flex text-[10px] px-2 py-0.5 bg-amber-950/25 text-amber-300/85 border border-amber-900/35 rounded-md font-medium items-center space-x-1">
                  <Zap className="h-3 w-3 text-amber-400/80" />
                  <span>LONDON PRIME</span>
                </span>
              )}
              <button
                onClick={onRefreshScreening}
                disabled={isScreeningLoading}
                className="flex items-center space-x-1.5 bg-[#151821] hover:bg-[#1d212d] active:bg-[#222634] text-slate-300 text-[11px] font-medium px-2.5 py-1 border border-[#232733] hover:border-[#2f3545] rounded-md transition-all disabled:opacity-50"
              >
                <RotateCw className={`h-3 w-3 ${isScreeningLoading ? "animate-spin text-slate-400" : "text-slate-500"}`} />
                <span>{isScreeningLoading ? "Scanning..." : "Scan Watchlist"}</span>
              </button>
            </>
          )}

          {activeTab === "positions" && (
            <span className="text-[10px] text-slate-400 px-2 py-0.5 bg-[#151821] border border-[#232733] rounded-md flex items-center space-x-1.5">
              <ShieldCheck className="h-3 w-3 text-emerald-400/80" />
              <span>Isolated-Margin Safe (4% Max DD)</span>
            </span>
          )}

          {activeTab === "history" && (
            <div className="flex items-center space-x-2">
              <select
                value={tradeSymbolFilter}
                onChange={(e) => onTradeSymbolFilterChange?.(e.target.value)}
                aria-label="Filter trades by symbol"
                className="bg-[#151821] border border-[#232733] rounded-md px-2 py-0.5 text-[10px] text-slate-300 focus:outline-none focus:border-slate-500"
              >
                {uniqueTradeSymbols.map((sym) => (
                  <option key={sym} value={sym}>
                    {sym === "ALL" ? "ALL PAIRS" : sym}
                  </option>
                ))}
              </select>
              <span className="text-[10px] text-slate-400 px-2 py-0.5 bg-[#151821] border border-[#232733] rounded-md flex items-center space-x-1.5">
                <Database className="h-3 w-3 text-slate-400" />
                <span>SQLite WAL Audit</span>
              </span>
            </div>
          )}

          {activeTab === "reflections" && (
            <span className="text-[10px] text-slate-400 px-2 py-0.5 bg-[#151821] border border-[#232733] rounded-md flex items-center space-x-1.5">
              <Brain className="h-3 w-3 text-emerald-400/80" />
              <span>Post-Trade Retrospective Memory</span>
            </span>
          )}

          {activeTab === "simulator" && (
            <span className="text-[10px] text-slate-400 px-2 py-0.5 bg-[#151821] border border-[#232733] rounded-md flex items-center space-x-1.5">
              <BarChart2 className="h-3 w-3 text-slate-400" />
              <span>15m Candle Simulation</span>
            </span>
          )}
        </div>
      </div>

      <div className="p-4">
        {positions.length > 0 && activeTab !== "positions" && (
          <div className="mb-4 px-3.5 py-2.5 bg-emerald-950/20 border border-emerald-900/40 rounded-lg flex flex-col sm:flex-row sm:items-center justify-between font-mono text-xs gap-2">
            <div className="flex items-center space-x-2.5 overflow-x-auto no-scrollbar">
              <span className="flex h-2 w-2 relative shrink-0">
                <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75" />
                <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500" />
              </span>
              <span className="font-semibold text-slate-100 whitespace-nowrap flex items-center space-x-1">
                <Zap className="h-3.5 w-3.5 text-emerald-400" />
                <span>ACTIVE POSITION: {positions[0].symbol}</span>
              </span>
              {positions.length > 1 && (
                <span className="px-1.5 py-0.5 rounded text-[10px] bg-slate-800 text-slate-300 border border-slate-700 whitespace-nowrap">
                  +{positions.length - 1} MORE
                </span>
              )}
              <span
                className={`px-1.5 py-0.5 rounded text-[10px] font-medium whitespace-nowrap ${
                  positions[0].side === "LONG"
                    ? "bg-emerald-950/40 text-emerald-400 border border-emerald-900/40"
                    : "bg-rose-950/40 text-rose-400 border border-rose-900/40"
                }`}
              >
                {positions[0].side} {positions[0].leverage}x
              </span>
              <span className="text-slate-400 text-[11px] whitespace-nowrap tabular-nums">Size: {positions[0].size}</span>
              <span className="text-slate-400 text-[11px] whitespace-nowrap tabular-nums">
                Entry: ${formatPrice(positions[0].entry_price)}
              </span>
              <span className="text-slate-400 text-[11px] whitespace-nowrap tabular-nums">
                Mark: ${formatPrice(positions[0].mark_price)}
              </span>
              <span
                className={`font-bold whitespace-nowrap tabular-nums ${
                  positions[0].unrealized_pnl >= 0 ? "text-emerald-400" : "text-rose-400"
                }`}
              >
                uPnL: {formatSignedUsd(positions[0].unrealized_pnl)}
              </span>
            </div>
            <button
              onClick={() => selectTab("positions")}
              className="px-2.5 py-1 bg-[#222634] hover:bg-[#2c3244] text-slate-200 border border-slate-600/50 rounded text-[11px] font-medium transition-all shrink-0 text-center"
            >
              View Full Position Tab -&gt;
            </button>
          </div>
        )}

        {activeTab === "screener" && <MarketRadarTab screeningData={screeningData} />}
        {activeTab === "positions" && <ActivePositionsTab positions={positions} onClosePosition={onClosePosition} />}
        {activeTab === "history" && (
          <TradeLedgerTab trades={trades} tradeSymbolFilter={tradeSymbolFilter} tradeAudit={tradeAudit} />
        )}
        {activeTab === "reflections" && <ReflectionsTab reflections={reflections} />}
        {activeTab === "simulator" && (
          <BacktestSimulatorTab
            uniqueTradeSymbols={uniqueTradeSymbols}
            backtestSymbol={backtestSymbol}
            setBacktestSymbol={setBacktestSymbol}
            backtestDays={backtestDays}
            setBacktestDays={setBacktestDays}
            backtestInitialEquity={backtestInitialEquity}
            setBacktestInitialEquity={setBacktestInitialEquity}
            backtestResult={backtestResult}
            backtestLoading={backtestLoading}
            onRunBacktest={onRunBacktest}
          />
        )}
      </div>
    </div>
  );
};
