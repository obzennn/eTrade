"use client";

import React, { useState } from "react";
import { ShieldCheck, Crosshair } from "lucide-react";
import {
  computePositionRiskMetrics,
  formatHoldDuration,
  formatPrice,
  formatSignedUsd,
  Position,
} from "@/lib/formatters";

interface ActivePositionsTabProps {
  positions: Position[];
  onClosePosition?: (symbol: string) => Promise<void>;
}

export const ActivePositionsTab: React.FC<ActivePositionsTabProps> = ({ positions, onClosePosition }) => {
  const [closingSymbol, setClosingSymbol] = useState<string | null>(null);
  const [confirmingCloseSymbol, setConfirmingCloseSymbol] = useState<string | null>(null);

  const handleClose = async (symbol: string) => {
    if (!onClosePosition) return;
    setClosingSymbol(symbol);
    setConfirmingCloseSymbol(null);
    try {
      await onClosePosition(symbol);
    } finally {
      setClosingSymbol(null);
    }
  };

  if (positions.length === 0) {
    return (
      <div className="py-8 text-center text-slate-400 text-xs font-mono flex flex-col items-center justify-center space-y-2">
        <div className="p-2 bg-[#11131a] border border-[#232733] rounded-full text-slate-500">
          <ShieldCheck className="h-5 w-5" />
        </div>
        <span className="text-slate-300 font-medium">No open futures positions currently.</span>
        <span className="text-[11px] text-slate-500">
          Autonomous AI Trading Council is screening for high-confluence entry setups.
        </span>
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs font-mono border-collapse">
        <thead>
          <tr className="text-slate-400 text-[10px] uppercase tracking-wider border-b border-[#232733] bg-[#11131a]/80">
            <th className="py-2.5 px-3 rounded-l-lg">Contract</th>
            <th className="py-2.5 px-3">Side &amp; Lev</th>
            <th className="py-2.5 px-3">Size</th>
            <th className="py-2.5 px-3">Entry Price</th>
            <th className="py-2.5 px-3">Mark Price</th>
            <th className="py-2.5 px-3">SL / Trailing</th>
            <th className="py-2.5 px-3">Take Profit</th>
            <th className="py-2.5 px-3">R-Mult / Stage</th>
            <th className="py-2.5 px-3">Hold Time</th>
            <th className="py-2.5 px-3">Unrealized PnL</th>
            <th className="py-2.5 px-3 text-right rounded-r-lg">Action</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#232733]/50 text-slate-300">
          {positions.map((pos, i) => {
            const isProfit = pos.unrealized_pnl >= 0;
            const isClosing = closingSymbol === pos.symbol;
            const isConfirming = confirmingCloseSymbol === pos.symbol;
            const riskMetrics = computePositionRiskMetrics(pos);

            return (
              <tr key={`${pos.symbol}-${i}`} className="hover:bg-[#11131a]/50 transition-colors">
                <td className="py-2.5 px-3 font-semibold text-slate-100">{pos.symbol} Perp</td>
                <td className="py-2.5 px-3">
                  <span
                    className={`px-2 py-0.5 rounded text-[10px] font-medium ${
                      pos.side === "LONG"
                        ? "bg-emerald-950/30 text-emerald-400/80 border border-emerald-900/30"
                        : "bg-rose-950/30 text-rose-400/80 border border-rose-900/30"
                    }`}
                  >
                    {pos.side} {pos.leverage}x
                  </span>
                </td>
                <td className="py-2.5 px-3 tabular-nums font-medium">{pos.size}</td>
                <td className="py-2.5 px-3 tabular-nums">${formatPrice(pos.entry_price)}</td>
                <td className="py-2.5 px-3 tabular-nums">${formatPrice(pos.mark_price)}</td>
                <td className="py-2.5 px-3 tabular-nums text-rose-300/90">
                  {riskMetrics.activeStop > 0 ? `$${formatPrice(riskMetrics.activeStop)}` : "—"}
                </td>
                <td className="py-2.5 px-3 tabular-nums text-emerald-300/90">
                  {pos.take_profit && pos.take_profit > 0 ? `$${formatPrice(pos.take_profit)}` : "—"}
                </td>
                <td className="py-2.5 px-3">
                  <div className="flex items-center space-x-1.5">
                    <span className={`tabular-nums font-semibold ${riskMetrics.rMult >= 0 ? "text-emerald-400/90" : "text-rose-400/90"}`}>
                      {riskMetrics.rMult >= 0 ? "+" : ""}
                      {riskMetrics.rMult.toFixed(2)}R
                    </span>
                    <span className={`inline-flex items-center space-x-1 text-[9px] px-1.5 py-0.5 rounded border ${riskMetrics.stageStyle}`}>
                      {riskMetrics.stage === "TRAIL" ? <Crosshair className="h-2.5 w-2.5" /> : <ShieldCheck className="h-2.5 w-2.5" />}
                      <span>{riskMetrics.stageLabel}</span>
                    </span>
                  </div>
                </td>
                <td className="py-2.5 px-3 tabular-nums text-slate-400">{formatHoldDuration(pos.entry_time)}</td>
                <td className={`py-2.5 px-3 font-medium tabular-nums ${isProfit ? "text-emerald-400/90" : "text-rose-400/90"}`}>
                  {formatSignedUsd(pos.unrealized_pnl)}
                </td>
                <td className="py-2.5 px-3 text-right">
                  {onClosePosition &&
                    (isConfirming ? (
                      <div className="inline-flex items-center space-x-1">
                        <button
                          onClick={() => handleClose(pos.symbol)}
                          disabled={isClosing}
                          className="px-2 py-1 bg-rose-900/70 hover:bg-rose-800 text-rose-100 border border-rose-700/60 rounded text-[10px] font-semibold uppercase tracking-wider transition-colors disabled:opacity-50"
                        >
                          {isClosing ? "..." : "Confirm"}
                        </button>
                        <button
                          onClick={() => setConfirmingCloseSymbol(null)}
                          className="px-1.5 py-1 bg-[#11131a] hover:bg-[#222634] text-slate-400 border border-[#232733] rounded text-[10px]"
                        >
                          ×
                        </button>
                      </div>
                    ) : (
                      <button
                        onClick={() => setConfirmingCloseSymbol(pos.symbol)}
                        disabled={isClosing}
                        className="px-2.5 py-1 bg-rose-950/25 hover:bg-rose-900/40 text-rose-300 border border-rose-900/30 rounded text-[10px] font-medium uppercase tracking-wider transition-colors disabled:opacity-50"
                      >
                        {isClosing ? "Closing..." : "Close"}
                      </button>
                    ))}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};
