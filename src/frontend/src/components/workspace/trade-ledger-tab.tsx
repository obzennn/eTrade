"use client";

import React from "react";
import { formatMicroUsd, formatPrice, formatSignedUsd, Trade, TradeAuditSummary } from "@/lib/formatters";

interface TradeLedgerTabProps {
  trades: Trade[];
  tradeSymbolFilter: string;
  tradeAudit?: TradeAuditSummary | null;
}

export const TradeLedgerTab: React.FC<TradeLedgerTabProps> = ({ trades, tradeSymbolFilter, tradeAudit }) => {
  const filteredTrades =
    tradeSymbolFilter && tradeSymbolFilter !== "ALL"
      ? trades.filter((t) => t.symbol === tradeSymbolFilter)
      : trades;

  return (
    <div className="space-y-3">
      {/* Ground-Truth Historical Trade Audit Summary Ribbon */}
      {tradeAudit && tradeAudit.total_trades > 0 && (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 bg-[#11131a] border border-[#232733] rounded-lg p-2.5 font-mono text-xs">
          <div>
            <span className="text-[9px] text-slate-500 block uppercase">Closed Trades</span>
            <span className="font-bold text-slate-100 tabular-nums">
              {tradeAudit.total_trades}{" "}
              <span className="text-[10px] font-normal text-slate-400">
                ({tradeAudit.wins}W/{tradeAudit.losses}L)
              </span>
            </span>
          </div>
          <div>
            <span className="text-[9px] text-slate-500 block uppercase">Win Rate</span>
            <span className="font-bold text-emerald-400/90 tabular-nums">{tradeAudit.win_rate}%</span>
          </div>
          <div>
            <span className="text-[9px] text-slate-500 block uppercase">Profit Factor</span>
            <span className="font-bold text-slate-100 tabular-nums">{tradeAudit.profit_factor}x</span>
          </div>
          <div>
            <span className="text-[9px] text-slate-500 block uppercase">Expectancy / Trade</span>
            <span className={`font-bold tabular-nums ${tradeAudit.expectancy >= 0 ? "text-emerald-400/90" : "text-rose-400/90"}`}>
              {formatSignedUsd(tradeAudit.expectancy)}
            </span>
          </div>
          <div>
            <span className="text-[9px] text-slate-500 block uppercase">Net After Fees</span>
            <span className={`font-bold tabular-nums ${tradeAudit.net_after_commission >= 0 ? "text-emerald-400/90" : "text-rose-400/90"}`}>
              {formatSignedUsd(tradeAudit.net_after_commission)}
            </span>
          </div>
          <div>
            <span className="text-[9px] text-slate-500 block uppercase">Max Drawdown</span>
            <span className="font-bold text-amber-400/85 tabular-nums">{tradeAudit.max_drawdown}%</span>
          </div>
        </div>
      )}

      {filteredTrades.length === 0 ? (
        <div className="py-8 text-center text-slate-500 text-xs font-mono">
          No trades recorded yet in SQLite database for {tradeSymbolFilter === "ALL" ? "any pair" : tradeSymbolFilter}.
        </div>
      ) : (
        <div className="overflow-x-auto max-h-[380px] overflow-y-auto">
          <table className="w-full text-left text-xs font-mono border-collapse">
            <thead className="sticky top-0 z-10 bg-[#11131a]">
              <tr className="text-slate-400 text-[10px] uppercase tracking-wider border-b border-[#232733]">
                <th className="py-2.5 px-3">ID</th>
                <th className="py-2.5 px-3">Symbol</th>
                <th className="py-2.5 px-3">Status</th>
                <th className="py-2.5 px-3">Side &amp; Lev</th>
                <th className="py-2.5 px-3">Qty</th>
                <th className="py-2.5 px-3">Entry Price</th>
                <th className="py-2.5 px-3">Exit Price</th>
                <th className="py-2.5 px-3">Realized PnL</th>
                <th className="py-2.5 px-3">Fee</th>
                <th className="py-2.5 px-3 text-right">Exit / Entry Time</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#232733]/50 text-slate-300">
              {filteredTrades.map((t) => {
                const isProfit = (t.realized_pnl || 0) >= 0;
                const entryPrice = t.entry_price || t.price || 0;
                const exitPrice = t.exit_price || 0;
                const statusStr = (t.status || (exitPrice > 0 ? "CLOSED" : "OPEN")).toUpperCase();
                const isOpen = statusStr === "OPEN";
                return (
                  <tr key={t.id} className="hover:bg-[#11131a]/50 transition-colors">
                    <td className="py-2.5 px-3 text-slate-500 tabular-nums">#{t.id}</td>
                    <td className="py-2.5 px-3 font-semibold text-slate-100">{t.symbol}</td>
                    <td className="py-2.5 px-3">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[9px] font-medium ${
                          isOpen
                            ? "bg-emerald-950/40 text-emerald-300 border border-emerald-800/50"
                            : "bg-slate-800/60 text-slate-400 border border-slate-700/40"
                        }`}
                      >
                        {statusStr}
                      </span>
                    </td>
                    <td className="py-2.5 px-3">
                      <span
                        className={`px-2 py-0.5 rounded text-[10px] font-medium ${
                          t.side === "LONG"
                            ? "bg-emerald-950/30 text-emerald-400/80 border border-emerald-900/30"
                            : "bg-rose-950/30 text-rose-400/80 border border-rose-900/30"
                        }`}
                      >
                        {t.side} {t.leverage ? `${t.leverage}x` : ""}
                      </span>
                    </td>
                    <td className="py-2.5 px-3 tabular-nums font-medium">{t.qty}</td>
                    <td className="py-2.5 px-3 tabular-nums">${formatPrice(entryPrice)}</td>
                    <td className="py-2.5 px-3 tabular-nums">{exitPrice > 0 ? `$${formatPrice(exitPrice)}` : "—"}</td>
                    <td
                      className={`py-2.5 px-3 font-medium tabular-nums ${
                        isOpen ? "text-slate-400" : isProfit ? "text-emerald-400/90" : "text-rose-400/90"
                      }`}
                    >
                      {isOpen ? "OPEN" : formatSignedUsd(t.realized_pnl || 0)}
                    </td>
                    <td className="py-2.5 px-3 tabular-nums text-slate-400">
                      ${formatMicroUsd(Math.abs(Number(t.commission) || 0))}
                    </td>
                    <td className="py-2.5 px-3 text-slate-400 tabular-nums text-right">
                      {t.exit_time || t.created_at || t.entry_time || "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
