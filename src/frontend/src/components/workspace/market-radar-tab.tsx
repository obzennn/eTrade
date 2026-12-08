"use client";

import React, { useState } from "react";
import { Search, Filter, Zap, RotateCw, Lock } from "lucide-react";
import { formatPrice, ScreenedSymbol, ScreeningReport } from "@/lib/formatters";

interface MarketRadarTabProps {
  screeningData?: ScreeningReport | null;
}

export const MarketRadarTab: React.FC<MarketRadarTabProps> = ({ screeningData }) => {
  const [searchQuery, setSearchQuery] = useState("");
  const [eligibleOnly, setEligibleOnly] = useState(false);
  const [actionableOnly, setActionableOnly] = useState(false);

  const screeningItems: ScreenedSymbol[] =
    screeningData?.items && screeningData.items.length > 0 ? screeningData.items : [];
  const bestSetup = screeningData?.best_setup || (screeningItems.length > 0 ? screeningItems[0] : null);
  const session = screeningData?.session;

  const totalUniverseCount =
    screeningData?.total_universe_count ?? screeningData?.total_screened ?? screeningItems.length;
  const capitalEligibleCount =
    screeningData?.capital_eligible_count ??
    screeningItems.filter((i) => i.capital_eligible !== false).length;
  const deepScreenedCount = screeningData?.deep_screened_count ?? screeningItems.length;

  const isAsiaDefense =
    session?.is_asia_defense ??
    (typeof session?.hour_utc === "number" ? session.hour_utc >= 0 && session.hour_utc < 6 : false);
  const getActionableHurdle = (sym: string) => {
    const upper = sym.toUpperCase();
    const isSecondaryMajor = upper.includes("BTC") || upper.includes("ETH") || upper.includes("BNB");
    if (isSecondaryMajor) return isAsiaDefense ? 75 : 65;
    return isAsiaDefense ? 60 : 40;
  };

  const filteredItems = screeningItems.filter((item) => {
    if (searchQuery.trim() && !item.symbol.toLowerCase().includes(searchQuery.trim().toLowerCase())) return false;
    if (eligibleOnly && item.capital_eligible === false) return false;
    if (
      actionableOnly &&
      (item.capital_eligible === false || Math.abs(item.confluence_score || 0) < getActionableHurdle(item.symbol))
    ) {
      return false;
    }
    return true;
  });

  return (
    <div className="space-y-3">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-2 bg-[#11131a] px-3 py-2 rounded-lg border border-[#232733] font-mono text-[11px]">
        <div className="flex items-center flex-wrap gap-1.5 text-slate-400">
          <span className="px-2 py-0.5 bg-[#151821] border border-[#232733] rounded text-slate-300 tabular-nums">
            UNIVERSE: <strong className="text-slate-100">{totalUniverseCount}</strong>
          </span>
          <span className="text-slate-600">-&gt;</span>
          <span className="px-2 py-0.5 bg-[#151821] border border-[#232733] rounded text-emerald-400/90 tabular-nums">
            ELIGIBLE: <strong>{capitalEligibleCount}</strong>
          </span>
          <span className="text-slate-600">-&gt;</span>
          <span className="px-2 py-0.5 bg-[#151821] border border-[#232733] rounded text-slate-300 tabular-nums">
            DEEP RADAR: <strong className="text-slate-100">{deepScreenedCount}</strong>
          </span>
        </div>

        <div className="flex items-center flex-wrap gap-2">
          <div className="relative flex items-center">
            <Search className="h-3 w-3 text-slate-500 absolute left-2.5 pointer-events-none" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search perp..."
              aria-label="Search perpetual pair"
              className="bg-[#151821] border border-[#232733] focus:border-slate-500 rounded-md pl-7 pr-2.5 py-1 text-[11px] text-slate-200 placeholder-slate-500 focus:outline-none w-32 sm:w-40"
            />
          </div>
          <button
            onClick={() => setEligibleOnly((v) => !v)}
            className={`flex items-center space-x-1 px-2 py-1 rounded-md border text-[10px] font-medium transition-colors ${
              eligibleOnly
                ? "bg-emerald-950/30 text-emerald-300 border-emerald-800/60"
                : "bg-[#151821] text-slate-400 border-[#232733] hover:text-slate-200"
            }`}
          >
            <Filter className="h-2.5 w-2.5" />
            <span>Eligible Only</span>
          </button>
          <button
            onClick={() => setActionableOnly((v) => !v)}
            className={`flex items-center space-x-1 px-2 py-1 rounded-md border text-[10px] font-medium transition-colors ${
              actionableOnly
                ? "bg-amber-950/30 text-amber-300 border-amber-800/60"
                : "bg-[#151821] text-slate-400 border-[#232733] hover:text-slate-200"
            }`}
          >
            <Zap className="h-2.5 w-2.5" />
            <span>Actionable Only</span>
          </button>
        </div>
      </div>

      <div className="overflow-x-auto max-h-[380px] overflow-y-auto border border-[#232733]/60 rounded-lg">
        <table className="w-full text-left font-mono text-xs border-collapse">
          <thead className="sticky top-0 z-10 bg-[#11131a]">
            <tr className="text-slate-400 text-[10px] uppercase tracking-wider border-b border-[#232733]">
              <th className="py-2.5 px-3">Asset</th>
              <th className="py-2.5 px-3">Price</th>
              <th className="py-2.5 px-3">24h Chg</th>
              <th className="py-2.5 px-3">Min Notional</th>
              <th className="py-2.5 px-3">RSI (14)</th>
              <th className="py-2.5 px-3">EMA200</th>
              <th className="py-2.5 px-3">RVOL</th>
              <th className="py-2.5 px-3">ATR %</th>
              <th className="py-2.5 px-3">SMC Confluence</th>
              <th className="py-2.5 px-3">Score</th>
              <th className="py-2.5 px-3">Recommendation</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#232733]/50 text-slate-300">
            {filteredItems.length === 0 ? (
              <tr>
                <td colSpan={11} className="py-8 text-center text-slate-500 font-mono text-xs">
                  {screeningItems.length === 0 ? (
                    <div className="flex flex-col items-center justify-center space-y-2">
                      <RotateCw className="h-4 w-4 animate-spin text-slate-500" />
                      <span>Connecting to all-perp market radar &amp; screening universe...</span>
                    </div>
                  ) : (
                    <span>No perpetual pairs match the current filter criteria.</span>
                  )}
                </td>
              </tr>
            ) : (
              filteredItems.map((item) => {
                const isPositive = item.change_24h_pct >= 0;
                const isBullish = item.bias === "LONG";
                const isBearish = item.bias === "SHORT";
                const inferredMinNotional =
                  item.min_notional ??
                  (item.symbol.includes("BTC") ? 100 : item.symbol.includes("ETH") ? 20 : 5);
                const atrPct = item.atr_pct ?? (item.price > 0 && item.atr > 0 ? (item.atr / item.price) * 100 : 0);

                return (
                  <tr key={item.symbol} className="hover:bg-[#11131a]/50 transition-colors">
                    <td className="py-2.5 px-3 font-semibold text-slate-100 flex items-center space-x-1.5">
                      <span>{item.symbol}</span>
                      {item.capital_eligible === false ? (
                        <span
                          className="inline-flex items-center space-x-1 text-[9px] px-1.5 py-0.5 bg-slate-800/80 text-slate-300 border border-slate-700/50 rounded tabular-nums"
                          title={item.capital_lock_reason || `Capital Locked (Requires >= $${inferredMinNotional} Min Notional)`}
                        >
                          <Lock className="h-2.5 w-2.5" />
                          <span>MIN ${inferredMinNotional}</span>
                        </span>
                      ) : item.symbol === bestSetup?.symbol ? (
                        <span className="text-[9px] px-1.5 py-0.5 bg-emerald-950/50 text-emerald-300 border border-emerald-800/60 rounded font-medium">
                          TOP
                        </span>
                      ) : null}
                    </td>
                    <td className="py-2.5 px-3 font-medium text-slate-100 tabular-nums">${formatPrice(item.price, item.tick_size)}</td>
                    <td className="py-2.5 px-3 tabular-nums">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] font-medium ${
                          isPositive
                            ? "bg-emerald-950/30 text-emerald-400/85 border border-emerald-900/30"
                            : "bg-rose-950/30 text-rose-400/85 border border-rose-900/30"
                        }`}
                      >
                        {isPositive ? "+" : ""}
                        {item.change_24h_pct.toFixed(2)}%
                      </span>
                    </td>
                    <td className="py-2.5 px-3 tabular-nums">
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded border ${
                          item.capital_eligible === false
                            ? "bg-slate-800/40 text-slate-400 border-slate-700/40"
                            : "bg-emerald-950/20 text-emerald-400/80 border-emerald-900/30"
                        }`}
                      >
                        ${inferredMinNotional}
                      </span>
                    </td>
                    <td className="py-2.5 px-3 tabular-nums font-medium text-slate-300">{item.rsi.toFixed(1)}</td>
                    <td className="py-2.5 px-3">
                      <span
                        className={`text-[9px] px-1.5 py-0.5 rounded font-medium ${
                          item.ema_status === "ABOVE"
                            ? "text-emerald-400/80 bg-emerald-950/20 border border-emerald-900/30"
                            : "text-rose-400/80 bg-rose-950/20 border border-rose-900/30"
                        }`}
                      >
                        {item.ema_status}
                      </span>
                    </td>
                    <td className="py-2.5 px-3 tabular-nums text-slate-300">{(item.rvol ?? 1.0).toFixed(2)}x</td>
                    <td className="py-2.5 px-3 tabular-nums text-slate-300">{atrPct.toFixed(2)}%</td>
                    <td className="py-2.5 px-3">
                      <div className="flex items-center space-x-1.5 text-[9px]">
                        {item.order_block_detected ? (
                          <span className="px-1.5 py-0.5 bg-slate-800/60 text-slate-300 border border-slate-700/40 rounded">OB</span>
                        ) : (
                          <span className="text-slate-600">—</span>
                        )}
                        {item.fvg_detected && (
                          <span className="px-1.5 py-0.5 bg-slate-800/60 text-slate-300 border border-slate-700/40 rounded">FVG</span>
                        )}
                      </div>
                    </td>
                    <td className="py-2.5 px-3 tabular-nums">
                      <span
                        className={`font-medium ${
                          item.confluence_score > 30
                            ? "text-emerald-400/85"
                            : item.confluence_score < -30
                            ? "text-rose-400/85"
                            : "text-slate-400"
                        }`}
                      >
                        {item.confluence_score > 0 ? `+${item.confluence_score}` : item.confluence_score}
                      </span>
                    </td>
                    <td className="py-2.5 px-3">
                      <span
                        className={`text-[10px] font-medium ${
                          isBullish ? "text-emerald-400/85" : isBearish ? "text-rose-400/85" : "text-slate-400"
                        }`}
                      >
                        {item.recommendation}
                      </span>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {bestSetup && (
        <div className="pt-2.5 border-t border-[#232733] flex flex-col sm:flex-row sm:items-center justify-between text-xs font-mono bg-[#11131a] px-3 py-2 rounded-lg border border-[#232733] gap-2">
          <div className="flex items-center space-x-2">
            <span className="text-slate-400 uppercase text-[10px] tracking-wider font-medium">Top Confluence:</span>
            <span className="text-slate-100 font-semibold">{bestSetup.symbol}</span>
            <span
              className={`text-[9px] px-1.5 py-0.5 rounded font-medium ${
                bestSetup.bias === "LONG"
                  ? "bg-emerald-950/30 text-emerald-400/85 border border-emerald-900/30"
                  : "bg-rose-950/30 text-rose-400/85 border border-rose-900/30"
              }`}
            >
              {bestSetup.bias}
            </span>
            <span className="text-slate-400 text-[11px] tabular-nums">
              Score: {bestSetup.confluence_score > 0 ? `+${bestSetup.confluence_score}` : bestSetup.confluence_score}
            </span>
          </div>
          <div className="text-[10px] text-slate-500 font-mono">
            {session?.active_session || "All-Perp Dynamic Liquidity & SMC Alignment"}
          </div>
        </div>
      )}
    </div>
  );
};
