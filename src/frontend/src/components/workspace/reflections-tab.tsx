"use client";

import React from "react";
import { AgentReflection, formatPrice, formatSignedUsd } from "@/lib/formatters";

interface ReflectionsTabProps {
  reflections: AgentReflection[];
}

export const ReflectionsTab: React.FC<ReflectionsTabProps> = ({ reflections }) => {
  if (reflections.length === 0) {
    return (
      <div className="py-8 text-center text-slate-500 text-xs font-mono">
        No post-trade AI reflections recorded yet. Reflections are generated automatically when a trade settles.
      </div>
    );
  }

  return (
    <div className="space-y-2.5 max-h-[380px] overflow-y-auto pr-1">
      {reflections.map((r) => {
        const isWin = (r.realized_pnl || 0) >= 0;
        return (
          <div key={r.id} className="bg-[#11131a] border border-[#232733] rounded-lg p-3 font-mono text-xs space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#232733] pb-1.5">
              <div className="flex items-center space-x-2">
                <span className="text-slate-400">Trade #{r.trade_id}</span>
                <span className="font-bold text-slate-100">{r.symbol}</span>
                {r.side && (
                  <span
                    className={`px-1.5 py-0.5 rounded text-[9px] font-medium ${
                      r.side === "LONG"
                        ? "bg-emerald-950/30 text-emerald-400 border border-emerald-900/40"
                        : "bg-rose-950/30 text-rose-400 border border-rose-900/40"
                    }`}
                  >
                    {r.side}
                  </span>
                )}
                {r.entry_price && r.exit_price ? (
                  <span className="text-[11px] text-slate-400 tabular-nums">
                    ${formatPrice(r.entry_price)} -&gt; ${formatPrice(r.exit_price)}
                  </span>
                ) : null}
              </div>
              <div className="flex items-center space-x-2">
                <span className={`font-bold tabular-nums ${isWin ? "text-emerald-400/90" : "text-rose-400/90"}`}>
                  {formatSignedUsd(r.realized_pnl)}
                </span>
                <span className="text-[10px] text-slate-500 tabular-nums">{r.created_at || ""}</span>
              </div>
            </div>
            <p className="text-[11px] text-slate-300 leading-relaxed">{r.reflection_notes}</p>
            {r.strategy_adjustments && (
              <div className="text-[10px] text-amber-300/90 bg-amber-950/20 border border-amber-900/30 rounded px-2 py-1">
                <strong className="uppercase tracking-wider text-amber-400">Adjustment: </strong>
                {r.strategy_adjustments}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
};
