"use client";

import React, { useState, useEffect } from "react";
import { AlertTriangle, Cpu, Clock, Crosshair } from "lucide-react";
import type { SessionInfo } from "@/lib/formatters";

export type { SessionInfo };

interface NavbarProps {
  tradingMode: string;
  symbol: string;
  autoPairSelection?: boolean;
  llmConnected?: boolean;
  activeModel: string;
  sessionInfo?: SessionInfo | null;
  discordConfigured?: boolean;
  onPanicClick: () => void;
  isPanicLoading: boolean;
  onTestDiscord?: () => void;
  isDiscordTesting?: boolean;
}

export const Navbar: React.FC<NavbarProps> = ({
  tradingMode,
  symbol,
  autoPairSelection = true,
  llmConnected,
  activeModel,
  sessionInfo,
  discordConfigured = true,
  onPanicClick,
  isPanicLoading,
  onTestDiscord,
  isDiscordTesting = false,
}) => {
  const isAiConnected = llmConnected ?? true;
  const [timeStr, setTimeStr] = useState({ utc: "--:--:-- UTC", wib: "--:--:-- WIB" });
  const [clientSession, setClientSession] = useState({
    isLondon: false,
    isNY: false,
    isAsia: false,
    isOverlap: false,
  });

  useEffect(() => {
    const updateTime = () => {
      const now = new Date();
      const utc = now.toUTCString().split(" ")[4] + " UTC";
      // WIB is UTC+7
      const wibDate = new Date(now.getTime() + 7 * 60 * 60 * 1000);
      const wibHours = String(wibDate.getUTCHours()).padStart(2, "0");
      const wibMinutes = String(wibDate.getUTCMinutes()).padStart(2, "0");
      const wibSeconds = String(wibDate.getUTCSeconds()).padStart(2, "0");
      const wib = `${wibHours}:${wibMinutes}:${wibSeconds} WIB`;
      setTimeStr({ utc, wib });

      // Autonomous client-side session determination based on UTC hours
      const hourUtc = now.getUTCHours() + now.getUTCMinutes() / 60;
      const isLondon = hourUtc >= 7.0 && hourUtc < 15.0; // 14:00 - 22:00 WIB
      const isNY = hourUtc >= 13.0 && hourUtc < 21.0; // 20:00 - 04:00 WIB
      const isAsia = hourUtc >= 0.0 && hourUtc < 8.0; // 07:00 - 15:00 WIB
      const isOverlap = isLondon && isNY;

      setClientSession({ isLondon, isNY, isAsia, isOverlap });
    };
    updateTime();
    const timer = setInterval(updateTime, 1000);
    return () => clearInterval(timer);
  }, []);

  const isLondonActive = sessionInfo?.is_london !== undefined ? Boolean(sessionInfo.is_london) : clientSession.isLondon;
  const isAsiaActive = sessionInfo?.is_asia !== undefined ? Boolean(sessionInfo.is_asia) : clientSession.isAsia;
  const isNYActive = sessionInfo?.is_new_york !== undefined ? Boolean(sessionInfo.is_new_york) : clientSession.isNY;
  const isOverlapActive = (isLondonActive && isNYActive) || clientSession.isOverlap;

  const formatModelBadge = (model: string) => {
    if (!model) return "OFFLINE";
    if (model.startsWith("groq:")) {
      const name = model.replace("groq:", "");
      if (name.includes("120b")) return "GROQ 120B";
      if (name.includes("20b")) return "GROQ 20B";
      if (name.includes("70b")) return "GROQ 70B";
      if (name.includes("8b")) return "GROQ 8B";
      if (name.includes("32b")) return "GROQ 32B";
      if (name.includes("27b")) return "GROQ 27B";
      const clean = name.split("/").pop() || name;
      return `GROQ ${clean.split("-")[0].toUpperCase()}`;
    }
    if (model.includes("algorithmic")) return "ALGO FALLBACK";
    return model.toUpperCase();
  };

  return (
    <header className="border-b border-[#232733] bg-[#0c0d12] sticky top-0 z-50 select-none">
      <div className="max-w-7xl mx-auto px-4 h-12 flex items-center justify-between">
        {/* Left: Brand Identity, Trading Mode & Active Target Pair */}
        <div className="flex items-center space-x-2.5">
          <div className="flex items-center space-x-2">
            <span className="h-2 w-2 rounded-full bg-emerald-500/80" />
            <span className="font-mono font-bold text-sm tracking-wider text-slate-100">
              TRADEENGINE
            </span>
          </div>

          <div className="h-3.5 w-px bg-[#232733]" />

          {/* Trading Mode Badge (Calm slate) */}
          <span
            className={`text-[10px] font-mono font-medium tracking-wider px-2 py-0.5 rounded border ${
              tradingMode === "live"
                ? "bg-rose-950/30 text-rose-300 border-rose-900/40"
                : "bg-slate-800/50 text-slate-300 border-slate-700/50"
            }`}
          >
            {(tradingMode || "testnet").toUpperCase()} v3.5
          </span>

          {/* Active Dynamic Symbol Pill */}
          <div
            className="hidden sm:flex items-center space-x-1.5 text-[10px] font-mono font-medium px-2 py-0.5 rounded bg-[#11131a] text-slate-200 border border-[#232733]"
            title={autoPairSelection ? "Dynamic All-Perp Auto-Pair Target" : "Pinned Target Pair"}
          >
            <Crosshair className="h-3 w-3 text-emerald-400/80" />
            <span className="tabular-nums">{symbol || "AUTO"}</span>
            {autoPairSelection && (
              <span className="text-[9px] text-emerald-400/80 font-normal">AUTO</span>
            )}
          </div>
        </div>

        {/* Center: Market Session & Dual Clocks (Calm slate) */}
        <div className="hidden md:flex items-center space-x-2 text-[11px] font-mono text-slate-400 bg-[#11131a] px-3 py-1 border border-[#232733] rounded-lg">
          <Clock className="h-3.5 w-3.5 text-slate-500" />
          <span className="text-slate-300 tabular-nums">{timeStr.utc}</span>
          <span className="text-slate-600">|</span>
          <span className="text-slate-300 tabular-nums">{timeStr.wib}</span>
          <span className="text-slate-600">·</span>
          {isOverlapActive ? (
            <span className="text-amber-400/90 font-medium flex items-center space-x-1">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-400/80" />
              <span>LONDON / NY OVERLAP</span>
            </span>
          ) : isLondonActive ? (
            <span className="text-amber-400/90 font-medium flex items-center space-x-1">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-400/80" />
              <span>LONDON (14:00 WIB)</span>
            </span>
          ) : isNYActive ? (
            <span className="text-emerald-400/90 font-medium flex items-center space-x-1">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400/80" />
              <span>NEW YORK</span>
            </span>
          ) : isAsiaActive ? (
            <span className="text-slate-300 font-medium flex items-center space-x-1">
              <span className="h-1.5 w-1.5 rounded-full bg-slate-400" />
              <span>ASIA</span>
            </span>
          ) : (
            <span className="text-slate-500 flex items-center space-x-1">
              <span className="h-1.5 w-1.5 rounded-full bg-slate-600" />
              <span>OFF-PEAK</span>
            </span>
          )}
        </div>

        {/* Right: AI Telemetry & Calm Panic Trigger */}
        <div className="flex items-center space-x-2 text-xs font-mono">
          {/* AI Engine & Discord Capsule */}
          <div className="flex items-center space-x-2.5 bg-[#11131a] px-2.5 py-1 border border-[#232733] rounded-lg">
            {/* AI Engine */}
            <div className="flex items-center space-x-1.5">
              <Cpu className="h-3.5 w-3.5 text-slate-400" />
              <span className="text-slate-500 text-[10px]">AI</span>
              <span className="text-slate-200 font-medium text-[11px]">{formatModelBadge(activeModel)}</span>
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  isAiConnected ? "bg-emerald-500/80" : "bg-amber-500/80"
                }`}
              />
            </div>

            <span className="text-slate-700">|</span>

            {/* Discord Telemetry */}
            <div className="flex items-center space-x-1.5">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  discordConfigured ? "bg-emerald-500/80" : "bg-slate-600"
                }`}
              />
              <span className="text-slate-400 text-[10px]">
                DISCORD
              </span>
              {onTestDiscord && discordConfigured && (
                <button
                  onClick={onTestDiscord}
                  disabled={isDiscordTesting}
                  title="Send diagnostic test ping to Discord channel"
                  className="text-[9px] text-slate-300 hover:text-white font-medium px-1.5 py-0.5 bg-[#151821] hover:bg-[#222634] border border-[#232733] rounded transition-colors disabled:opacity-50"
                >
                  {isDiscordTesting ? "..." : "PING"}
                </button>
              )}
            </div>
          </div>

          {/* Calm Emergency Panic Button (No neon red glare) */}
          <button
            onClick={onPanicClick}
            disabled={isPanicLoading}
            className="flex items-center space-x-1.5 bg-rose-950/30 hover:bg-rose-900/50 active:bg-rose-900/70 text-rose-300 font-mono text-[11px] font-semibold px-2.5 py-1 rounded-lg border border-rose-900/40 transition-colors disabled:opacity-50 tracking-wide"
          >
            <AlertTriangle className="h-3 w-3 text-rose-400" />
            <span>{isPanicLoading ? "CLOSING..." : "KILLSWITCH"}</span>
          </button>
        </div>
      </div>
    </header>
  );
};
