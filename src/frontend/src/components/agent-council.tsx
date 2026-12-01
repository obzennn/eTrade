"use client";

import React from "react";
import { Cpu, TrendingUp, ShieldAlert, Crosshair, BookOpen, Check, X, AlertCircle, Clock } from "lucide-react";

export interface AgentItem {
  name: string;
  role: string;
  status: string;
  last_action?: string;
  last_output?: string;
}

interface AgentCouncilProps {
  agents: AgentItem[];
  lastDecision?: string;
  consensus?: boolean;
  deliberationReason?: string;
  postTradeCooldownRemaining?: number;
}

export const AgentCouncil: React.FC<AgentCouncilProps> = ({
  agents,
  lastDecision = "VETO",
  consensus = false,
  deliberationReason,
  postTradeCooldownRemaining = 0,
}) => {
  const getAgentRoleAbbr = (name: string) => {
    if (name.includes("Macro")) return "MACRO REGIME";
    if (name.includes("Quant")) return "QUANT STRATEGY";
    if (name.includes("Risk")) return "RISK GATEKEEPER";
    if (name.includes("Sniper")) return "EXECUTION SNIPER";
    return "MEMORY AUDITOR";
  };

  const getAgentReadiness = (status: string, lastOutput?: string) => {
    if (status === "ACTIVE") return 100;
    if (lastOutput && lastOutput !== "N/A" && lastOutput !== "IDLE" && lastOutput !== "STANDBY") return 100;
    return 50;
  };

  const getIcon = (name: string) => {
    if (name.includes("Macro")) return <TrendingUp className="h-3.5 w-3.5 text-slate-400" />;
    if (name.includes("Quant")) return <Cpu className="h-3.5 w-3.5 text-slate-400" />;
    if (name.includes("Risk")) return <ShieldAlert className="h-3.5 w-3.5 text-slate-400" />;
    if (name.includes("Sniper")) return <Crosshair className="h-3.5 w-3.5 text-slate-400" />;
    return <BookOpen className="h-3.5 w-3.5 text-slate-400" />;
  };

  const isApproved = consensus || lastDecision === "APPROVED";
  const cooldownSec = Number(postTradeCooldownRemaining) || 0;
  const formatCooldown = (sec: number) => {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${m}m ${String(s).padStart(2, "0")}s`;
  };

  return (
    <div className="bg-[#151821] border border-[#232733] rounded-xl p-4">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between pb-3 border-b border-[#232733] gap-2">
        <div className="flex items-center space-x-2.5 flex-wrap gap-y-1">
          <div className="flex items-center space-x-2">
            <span className="h-1.5 w-1.5 rounded-full bg-slate-400" />
            <h2 className="text-xs font-mono font-bold text-slate-100 uppercase tracking-wider">
              Autonomous AI Trading Council
            </h2>
          </div>
          <span className="text-[10px] font-mono font-medium px-2 py-0.5 bg-[#11131a] text-slate-300 border border-slate-700/40 rounded">
            5 AGENTS
          </span>
          <span className="hidden md:inline-block text-[10px] font-mono text-slate-500">
            • 15M CANDLE CADENCE • ZERO-TRUST RISK GATE
          </span>
          {cooldownSec > 0 && (
            <span
              className="flex items-center space-x-1 text-[10px] font-mono font-medium px-2 py-0.5 bg-amber-950/30 text-amber-300 border border-amber-900/40 rounded tabular-nums"
              title="BR-017 Mandatory Post-Trade Anti-FOMO Cooldown"
            >
              <Clock className="h-3 w-3 text-amber-400" />
              <span>COOLDOWN: {formatCooldown(cooldownSec)}</span>
            </span>
          )}
        </div>

        {/* Consensus Badge (Calm sage or calm slate) */}
        <div className="flex items-center space-x-2">
          <span className="text-[10px] text-slate-400 font-mono uppercase tracking-wider">
            Consensus:
          </span>
          {isApproved ? (
            <span className="flex items-center space-x-1 px-2.5 py-0.5 bg-emerald-950/30 text-emerald-400/90 border border-emerald-900/40 rounded-md font-mono font-medium text-[11px]">
              <Check className="h-3 w-3 text-emerald-400/80" />
              <span>APPROVED</span>
            </span>
          ) : (
            <span className="flex items-center space-x-1 px-2.5 py-0.5 bg-slate-800/60 text-slate-300 border border-slate-700/50 rounded-md font-mono font-medium text-[11px]">
              <X className="h-3 w-3 text-slate-400" />
              <span>VETO / MONITORING</span>
            </span>
          )}
        </div>
      </div>

      {/* Council Diagnostic Banner (Calm, low-contrast) */}
      <div
        className={`mt-2.5 px-3 py-2 rounded-lg border text-xs font-mono flex items-center justify-between transition-colors ${
          isApproved
            ? "bg-emerald-950/20 border-emerald-900/30 text-emerald-300/90"
            : "bg-[#11131a] border-[#232733] text-slate-300"
        }`}
      >
        <div className="flex items-center space-x-2 truncate">
          <AlertCircle className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          <span className="text-[10px] uppercase font-medium text-slate-400 tracking-wider shrink-0">
            TELEMETRY:
          </span>
          <span
            className="text-[11px] text-slate-300 truncate"
            title={
              deliberationReason ||
              "Waiting for confirmed 15m candle close. Risk Agent enforces minimum 1:2 RR ratio and max 4% drawdown."
            }
          >
            {deliberationReason ||
              "Waiting for confirmed 15m candle close. Risk Agent enforces minimum 1:2 RR ratio and max 4% drawdown."}
          </span>
        </div>
        <span className={`text-[10px] font-medium shrink-0 ml-2 ${isApproved ? "text-emerald-400/80" : "text-slate-400"}`}>
          {isApproved ? "ORDER DISPATCHED" : "GATEKEEPER ACTIVE"}
        </span>
      </div>

      {/* 5-Agent Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-2.5 mt-3">
        {agents.map((agent, idx) => {
          const readiness = getAgentReadiness(agent.status, agent.last_output);
          return (
            <div
              key={idx}
              className="bg-[#11131a] border border-[#232733] hover:border-[#2f3545] rounded-lg p-2.5 flex flex-col justify-between transition-all h-[155px]"
            >
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <div className="p-1 bg-[#151821] border border-[#232733] rounded">
                    {getIcon(agent.name)}
                  </div>
                  <span
                    className={`text-[9px] px-1.5 py-0.5 rounded font-mono font-medium ${
                      agent.status === "ACTIVE"
                        ? "bg-slate-800/60 text-slate-300 border border-slate-700/40"
                        : "bg-[#151821] text-slate-500 border border-[#232733]"
                    }`}
                  >
                    {agent.status}
                  </span>
                </div>

                <div className="text-[9px] font-mono font-medium text-slate-400 uppercase tracking-wider">
                  {getAgentRoleAbbr(agent.name)}
                </div>
                <h3 className="text-xs font-mono font-semibold text-slate-100 truncate">{agent.name}</h3>
                <p className="text-[10px] text-slate-500 font-mono truncate">{agent.role}</p>
              </div>

              <div>
                {/* Readiness Bar */}
                <div className="mb-2">
                  <div className="flex items-center justify-between text-[9px] font-mono text-slate-400 mb-0.5">
                    <span>READINESS</span>
                    <span className="font-medium text-slate-300">{agent.status === "ACTIVE" ? "ONLINE" : "STANDBY"}</span>
                  </div>
                  <div className="w-full bg-[#0c0d12] h-1.5 rounded-full overflow-hidden border border-[#232733]">
                    <div
                      className={`h-full transition-all duration-500 rounded-full ${
                        readiness === 100 ? "bg-emerald-500/70" : "bg-slate-500/60"
                      }`}
                      style={{ width: `${readiness}%` }}
                    />
                  </div>
                </div>

                {/* Action & Output */}
                <div className="pt-1.5 border-t border-[#232733] space-y-0.5 text-xs font-mono">
                  <div className="flex items-center justify-between text-[9px] text-slate-400">
                    <span>ACTION</span>
                    <span
                      className="text-slate-300 truncate max-w-[115px]"
                      title={agent.last_action || "Idle"}
                    >
                      {agent.last_action || "Idle"}
                    </span>
                  </div>
                  <div className="flex items-center justify-between text-[9px] text-slate-400">
                    <span>OUTPUT</span>
                    <span
                      className="text-slate-200 font-medium truncate max-w-[115px]"
                      title={agent.last_output || "—"}
                    >
                      {agent.last_output || "—"}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
