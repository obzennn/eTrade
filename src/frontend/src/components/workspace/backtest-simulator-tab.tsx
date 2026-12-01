"use client";

import React from "react";
import { RotateCw } from "lucide-react";
import { BacktestResult, EquityCurvePoint, formatMicroUsd, formatSignedUsd } from "@/lib/formatters";

interface BacktestSimulatorTabProps {
  uniqueTradeSymbols: string[];
  backtestSymbol: string;
  setBacktestSymbol?: (sym: string) => void;
  backtestDays: number;
  setBacktestDays: (days: number) => void;
  backtestInitialEquity: number;
  setBacktestInitialEquity: (eq: number) => void;
  backtestResult: BacktestResult | null;
  backtestLoading: boolean;
  onRunBacktest: () => void;
}

const EquityCurveSparkline: React.FC<{ points: EquityCurvePoint[] }> = ({ points }) => {
  if (!points || points.length < 2) return null;
  const width = 420;
  const height = 76;
  const pad = 6;
  const values = points.map((p) => p.equity);
  const minV = Math.min(...values);
  const maxV = Math.max(...values);
  const span = maxV - minV || 1;
  const coords = points.map((p, idx) => {
    const x = pad + (idx / (points.length - 1)) * (width - pad * 2);
    const y = height - pad - ((p.equity - minV) / span) * (height - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const isUp = values[values.length - 1] >= values[0];

  return (
    <div className="mt-2.5 pt-2 border-t border-[#232733]">
      <div className="flex items-center justify-between text-[9px] text-slate-500 mb-1">
        <span>EQUITY CURVE ({points.length} PTS)</span>
        <span className="tabular-nums">
          ${minV.toFixed(2)} - ${maxV.toFixed(2)}
        </span>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-[76px] bg-[#0c0d12] rounded border border-[#232733]">
        <polyline
          fill="none"
          stroke={isUp ? "#34d399" : "#fb7185"}
          strokeWidth="1.8"
          points={coords.join(" ")}
        />
      </svg>
    </div>
  );
};

export const BacktestSimulatorTab: React.FC<BacktestSimulatorTabProps> = ({
  uniqueTradeSymbols,
  backtestSymbol,
  setBacktestSymbol,
  backtestDays,
  setBacktestDays,
  backtestInitialEquity,
  setBacktestInitialEquity,
  backtestResult,
  backtestLoading,
  onRunBacktest,
}) => {
  const symbolChoices = uniqueTradeSymbols.filter((s) => s !== "ALL");
  const effectiveSymbols = symbolChoices.length > 0 ? symbolChoices : ["SOLUSDT", "ETHUSDT", "BTCUSDT"];

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
      <div className="lg:col-span-5 space-y-3 font-mono text-xs">
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
          <div>
            <label className="text-[10px] text-slate-400 block mb-1 uppercase tracking-wider font-medium">
              Symbol
            </label>
            <select
              value={backtestSymbol === "ALL" ? effectiveSymbols[0] : backtestSymbol}
              onChange={(e) => setBacktestSymbol?.(e.target.value)}
              className="w-full bg-[#11131a] border border-[#232733] rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-slate-500 text-xs"
            >
              {effectiveSymbols.map((sym) => (
                <option key={sym} value={sym}>
                  {sym}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="text-[10px] text-slate-400 block mb-1 uppercase tracking-wider font-medium">
              Window (15m)
            </label>
            <select
              value={backtestDays}
              onChange={(e) => setBacktestDays(Number(e.target.value))}
              className="w-full bg-[#11131a] border border-[#232733] rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-slate-500 text-xs"
            >
              <option value={3}>3 Days</option>
              <option value={7}>7 Days</option>
              <option value={14}>14 Days</option>
            </select>
          </div>

          <div>
            <label className="text-[10px] text-slate-400 block mb-1 uppercase tracking-wider font-medium">
              Capital (USDT)
            </label>
            <input
              type="number"
              min={10}
              max={100000}
              step={10}
              value={backtestInitialEquity}
              onChange={(e) => setBacktestInitialEquity(Math.max(10, Number(e.target.value) || 100))}
              className="w-full bg-[#11131a] border border-[#232733] rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none focus:border-slate-500 text-xs tabular-nums"
            />
          </div>
        </div>

        <button
          onClick={onRunBacktest}
          disabled={backtestLoading}
          className="w-full bg-slate-800 hover:bg-slate-700 active:bg-slate-600 text-slate-200 font-mono font-medium py-2 px-3 border border-slate-700/60 rounded-lg flex items-center justify-center space-x-2 transition text-xs disabled:opacity-50"
        >
          <RotateCw className={`h-3.5 w-3.5 ${backtestLoading ? "animate-spin text-slate-400" : "text-slate-400"}`} />
          <span>
            {backtestLoading
              ? "Simulating 15m OHLCV Candles..."
              : `Run 15m OHLCV Backtest (${backtestSymbol === "ALL" ? effectiveSymbols[0] : backtestSymbol})`}
          </span>
        </button>

        <p className="text-[10px] text-slate-500 leading-relaxed">
          Simulates bar-by-bar SMC + EMA200 + RiskVeto rules with 0.04% taker fee/side, 0.02% slippage, 0.85R breakeven, and 1.5R ATR trailing stop.
        </p>
      </div>

      <div className="lg:col-span-7 bg-[#11131a] border border-[#232733] rounded-xl p-3 font-mono text-xs">
        <div className="flex items-center justify-between mb-2">
          <span className="text-[10px] text-slate-400 uppercase tracking-wider font-medium">
            OHLCV Candle Simulation Results
          </span>
          {backtestResult?.data_source && (
            <span className="text-[9px] px-1.5 py-0.5 rounded bg-[#151821] border border-[#232733] text-slate-400">
              SOURCE: {backtestResult.data_source}
            </span>
          )}
        </div>

        {backtestResult ? (
          <>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              <div className="bg-[#151821] border border-[#232733] rounded-lg p-2">
                <span className="text-slate-500 block text-[9px]">WIN RATE</span>
                <span className="text-emerald-400/90 font-bold text-base tabular-nums">{backtestResult.win_rate}%</span>
              </div>
              <div className="bg-[#151821] border border-[#232733] rounded-lg p-2">
                <span className="text-slate-500 block text-[9px]">NET PNL</span>
                <span
                  className={`font-bold text-base tabular-nums ${
                    Number(backtestResult.net_pnl) >= 0 ? "text-emerald-400/90" : "text-rose-400/90"
                  }`}
                >
                  {formatSignedUsd(backtestResult.net_pnl)}
                </span>
              </div>
              <div className="bg-[#151821] border border-[#232733] rounded-lg p-2">
                <span className="text-slate-500 block text-[9px]">PROFIT FACTOR</span>
                <span className="text-slate-100 font-bold text-base tabular-nums">
                  {(backtestResult.profit_factor ?? 0).toFixed(2)}x
                </span>
              </div>
              <div className="bg-[#151821] border border-[#232733] rounded-lg p-2">
                <span className="text-slate-500 block text-[9px]">MAX DD</span>
                <span className="text-amber-400/85 font-bold text-base tabular-nums">{backtestResult.max_drawdown}%</span>
              </div>
              <div className="bg-[#151821] border border-[#232733] rounded-lg p-2">
                <span className="text-slate-500 block text-[9px]">TRADES</span>
                <span className="text-slate-100 font-bold text-sm tabular-nums">{backtestResult.total_trades}</span>
              </div>
              <div className="bg-[#151821] border border-[#232733] rounded-lg p-2">
                <span className="text-slate-500 block text-[9px]">EXPECTANCY</span>
                <span className="text-slate-200 font-bold text-sm tabular-nums">
                  {formatSignedUsd(backtestResult.expectancy ?? 0)}
                </span>
              </div>
              <div className="bg-[#151821] border border-[#232733] rounded-lg p-2">
                <span className="text-slate-500 block text-[9px]">SHARPE</span>
                <span className="text-slate-200 font-bold text-sm tabular-nums">
                  {(backtestResult.sharpe_ratio ?? 0).toFixed(2)}
                </span>
              </div>
              <div className="bg-[#151821] border border-[#232733] rounded-lg p-2">
                <span className="text-slate-500 block text-[9px]">FEES PAID</span>
                <span className="text-slate-300 font-bold text-sm tabular-nums">
                  ${formatMicroUsd(backtestResult.fees_paid ?? 0)}
                </span>
              </div>
            </div>
            {backtestResult.equity_curve && <EquityCurveSparkline points={backtestResult.equity_curve} />}
          </>
        ) : (
          <div className="h-[116px] flex flex-col items-center justify-center text-slate-500 text-[11px] space-y-1">
            <span>Select a pair, capital tier, and click Run 15m OHLCV Backtest.</span>
            <span className="text-[10px] text-slate-600">Uses live Binance klines or local WS candle buffers.</span>
          </div>
        )}
      </div>
    </div>
  );
};
