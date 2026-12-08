"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import type { AgentItem } from "@/components/agent-council";
import type {
  AgentReflection,
  Position,
  ScreeningReport,
  SessionInfo,
  Trade,
  TradeAuditSummary,
} from "@/lib/formatters";

export interface SystemStatus {
  running: boolean;
  exchange_provider?: string;
  trading_mode: string;
  active_symbol: string;
  auto_pair_selection?: boolean;
  btc_min_equity_threshold?: number;
  total_equity: number;
  available_balance?: number;
  wallet_balance?: number;
  daily_pnl: number;
  unrealized_pnl: number;
  daily_drawdown_pct: number;
  peak_equity?: number;
  day_start_equity?: number;
  killswitch_active?: boolean;
  rate_limit_banned?: boolean;
  rate_limit_banned_until?: number | null;
  post_trade_cooldown_remaining?: number;
  uptime_seconds: number;
  session?: SessionInfo | null;
}

export interface Deliberation {
  decision?: string;
  consensus?: boolean;
  symbol?: string;
  action?: string;
  reasoning?: string;
  risk_reason?: string;
  macro_regime?: string;
  quant_signal?: string;
  risk_decision?: string;
  optimal_order_type?: string;
}

const DEFAULT_STATUS: SystemStatus = {
  running: true,
  exchange_provider: "binance",
  trading_mode: "testnet",
  active_symbol: "AUTO",
  auto_pair_selection: true,
  total_equity: 0.0,
  daily_pnl: 0.0,
  unrealized_pnl: 0.0,
  daily_drawdown_pct: 0.0,
  post_trade_cooldown_remaining: 0,
  uptime_seconds: 0,
  session: null,
};

const DEFAULT_AGENTS: AgentItem[] = [
  { name: "MacroSentimentAgent", role: "Market Regime & Macro Analyst", status: "IDLE", last_action: "Macro Regime Analysis", last_output: "STANDBY" },
  { name: "QuantStrategyAgent", role: "Quantitative & SMC Strategist", status: "IDLE", last_action: "Quant Signal Generation", last_output: "STANDBY" },
  { name: "RiskVetoAgent", role: "Chief Risk Officer & Veto Gatekeeper", status: "IDLE", last_action: "Risk & Veto Verification", last_output: "STANDBY" },
  { name: "ExecutionSniperAgent", role: "Execution Sniper & Order Flow Specialist", status: "IDLE", last_action: "Order Flow Routing", last_output: "STANDBY" },
  { name: "ReflectionAuditAgent", role: "Post-Trade Auditor & Continuous Learner", status: "IDLE", last_action: "Post-Trade Audit", last_output: "STANDBY" },
];

export function applyLiveMtMToStatus(sPrev: SystemStatus, totalUnrealized: number): SystemStatus {
  const roundedUnrealized = Number(totalUnrealized.toFixed(4));
  const prevUnrealized = Number(sPrev.unrealized_pnl) || 0;
  let liveEquity = sPrev.total_equity;
  if (typeof sPrev.wallet_balance === "number" && sPrev.wallet_balance > 0) {
    liveEquity = Number((sPrev.wallet_balance + totalUnrealized).toFixed(2));
  } else if (sPrev.total_equity > 0) {
    liveEquity = Number((sPrev.total_equity + (totalUnrealized - prevUnrealized)).toFixed(2));
  }

  const liveDailyPnl =
    typeof sPrev.day_start_equity === "number" && sPrev.day_start_equity > 0 && liveEquity > 0
      ? Number((liveEquity - sPrev.day_start_equity).toFixed(2))
      : sPrev.daily_pnl;

  const livePeak =
    liveEquity > 0 ? Math.max(Number(sPrev.peak_equity || 0), liveEquity) : sPrev.peak_equity;
  const liveDrawdown =
    livePeak && livePeak > 0 && liveEquity > 0
      ? Number(Math.max(0, (livePeak - liveEquity) / livePeak).toFixed(4))
      : sPrev.daily_drawdown_pct;

  return {
    ...sPrev,
    unrealized_pnl: roundedUnrealized,
    total_equity: liveEquity,
    daily_pnl: liveDailyPnl,
    peak_equity: livePeak,
    daily_drawdown_pct: liveDrawdown,
  };
}

export function useTradingStream(showToast: (type: "success" | "warning" | "error", msg: string) => void) {
  const [status, setStatus] = useState<SystemStatus>(DEFAULT_STATUS);
  const [agents, setAgents] = useState<AgentItem[]>(DEFAULT_AGENTS);
  const [lastDeliberation, setLastDeliberation] = useState<Deliberation | null>(null);
  const [screeningData, setScreeningData] = useState<ScreeningReport | null>(null);
  const [positions, setPositions] = useState<Position[]>([]);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [tradeAudit, setTradeAudit] = useState<TradeAuditSummary | null>(null);
  const [reflections, setReflections] = useState<AgentReflection[]>([]);
  const [llmConnected, setLlmConnected] = useState(true);
  const [activeModel, setActiveModel] = useState("groq:openai/gpt-oss-120b");
  const [discordConfigured, setDiscordConfigured] = useState(true);
  const [wsConnected, setWsConnected] = useState(false);
  const [wsLatencyMs, setWsLatencyMs] = useState<number | null>(null);

  const API_BASE =
    process.env.NEXT_PUBLIC_API_URL ||
    (typeof window !== "undefined" ? "/api/v1" : "http://127.0.0.1:5000/api/v1");
  const isFetchingRef = useRef(false);
  const pendingFetchRef = useRef(false);
  const isMountedRef = useRef(true);
  const positionsRef = useRef<Position[]>([]);
  const showToastRef = useRef(showToast);

  useEffect(() => {
    positionsRef.current = positions;
  }, [positions]);

  useEffect(() => {
    showToastRef.current = showToast;
  }, [showToast]);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const requestWithFallback = useCallback(
    async (endpoint: string, options?: RequestInit): Promise<{ ok: boolean; status: number; data: Record<string, unknown> | null }> => {
      const DIRECT_BASE = "http://127.0.0.1:5000/api/v1";
      try {
        const res = await fetch(`${API_BASE}${endpoint}`, options);
        if (res.ok) {
          const data = await res.json();
          return { ok: true, status: res.status, data };
        }
        if (res.status >= 500 && API_BASE !== DIRECT_BASE) {
          const directRes = await fetch(`${DIRECT_BASE}${endpoint}`, options);
          const directData = await directRes.json().catch(() => null);
          return { ok: directRes.ok, status: directRes.status, data: directData };
        }
        const errData = await res.json().catch(() => null);
        return { ok: false, status: res.status, data: errData };
      } catch {
        if (API_BASE !== DIRECT_BASE) {
          try {
            const directRes = await fetch(`${DIRECT_BASE}${endpoint}`, options);
            const directData = await directRes.json().catch(() => null);
            return { ok: directRes.ok, status: directRes.status, data: directData };
          } catch {
            // Direct fallback also failed
          }
        }
        return { ok: false, status: 0, data: null };
      }
    },
    [API_BASE]
  );

  const fetchData = useCallback(async () => {
    if (isFetchingRef.current) {
      pendingFetchRef.current = true;
      return;
    }
    isFetchingRef.current = true;
    try {
      const fetchJson = async (endpoint: string) => {
        const result = await requestWithFallback(endpoint);
        return result.ok ? result.data : null;
      };

      do {
        pendingFetchRef.current = false;
        const [statusRes, agentsRes, screeningRes, positionsRes, tradesRes, auditRes, reflectionsRes, discordRes] =
          await Promise.allSettled([
            fetchJson("/status"),
            fetchJson("/agents/status"),
            fetchJson("/screening/status"),
            fetchJson("/positions"),
            fetchJson("/trades?limit=25"),
            fetchJson("/trades/audit"),
            fetchJson("/agents/reflections?limit=15"),
            fetchJson("/settings/discord"),
          ]);

        if (!isMountedRef.current) break;

        if (statusRes.status === "fulfilled" && statusRes.value) {
          setStatus(statusRes.value as unknown as SystemStatus);
        }
        if (agentsRes.status === "fulfilled" && agentsRes.value) {
          const data = agentsRes.value as {
            llm_connected?: boolean;
            active_model?: string;
            agents?: AgentItem[];
            last_deliberation?: Deliberation;
          };
          if (data.llm_connected !== undefined) setLlmConnected(Boolean(data.llm_connected));
          if (data.active_model) setActiveModel(data.active_model);
          if (data.agents && data.agents.length > 0) setAgents(data.agents);
          if (data.last_deliberation) setLastDeliberation(data.last_deliberation);
        }
        if (screeningRes.status === "fulfilled" && screeningRes.value) {
          setScreeningData(screeningRes.value as unknown as ScreeningReport);
        }
        if (positionsRes.status === "fulfilled" && Array.isArray(positionsRes.value)) {
          const fetchedPositions = positionsRes.value as Position[];
          positionsRef.current = fetchedPositions;
          setPositions(fetchedPositions);
        }
        if (tradesRes.status === "fulfilled" && tradesRes.value) {
          setTrades((tradesRes.value as { items?: Trade[] }).items || []);
        }
        if (auditRes.status === "fulfilled" && auditRes.value) {
          setTradeAudit(auditRes.value as unknown as TradeAuditSummary);
        }
        if (reflectionsRes.status === "fulfilled" && Array.isArray(reflectionsRes.value)) {
          setReflections(reflectionsRes.value as AgentReflection[]);
        }
        if (discordRes.status === "fulfilled" && discordRes.value) {
          const data = discordRes.value as { configured?: boolean; enabled?: boolean };
          setDiscordConfigured(Boolean(data.configured && data.enabled));
        }
      } while (pendingFetchRef.current && isMountedRef.current);
    } catch {
      // Backend might be offline
    } finally {
      isFetchingRef.current = false;
    }
  }, [requestWithFallback]);

  // Initial fetch + smart polling: 60s when WS connected, 10s fallback when disconnected
  useEffect(() => {
    fetchData();
    const pollMs = wsConnected ? 60000 : 10000;
    const interval = setInterval(fetchData, pollMs);
    return () => clearInterval(interval);
  }, [fetchData, wsConnected]);

  // 1-second cooldown countdown + WebSocket streaming lifecycle
  useEffect(() => {
    const cooldownTicker = setInterval(() => {
      setStatus((prev) => {
        const rem = Number(prev.post_trade_cooldown_remaining) || 0;
        if (rem <= 0) return prev;
        return { ...prev, post_trade_cooldown_remaining: rem - 1 };
      });
    }, 1000);

    let ws: WebSocket | null = null;
    let reconnectTimer: NodeJS.Timeout | null = null;
    let pingTimer: NodeJS.Timeout | null = null;
    let lastPingTime = 0;
    let lastPongTime = Date.now();
    let isMounted = true;
    let backoffDelay = 2000;

    const connectWS = () => {
      if (!isMounted) return;
      try {
        const wsProtocol =
          typeof window !== "undefined" && window.location.protocol === "https:" ? "wss:" : "ws:";
        const targetWsUrl =
          process.env.NEXT_PUBLIC_WS_URL ||
          (typeof window !== "undefined"
            ? `${wsProtocol}//${window.location.hostname || "127.0.0.1"}:5000/ws/stream`
            : "ws://127.0.0.1:5000/ws/stream");
        ws = new WebSocket(targetWsUrl);
        ws.onopen = () => {
          backoffDelay = 2000;
          lastPongTime = Date.now();
          if (isMounted) setWsConnected(true);
          lastPingTime = performance.now();
          try {
            ws?.send("ping");
          } catch {
            // ignore
          }
          if (pingTimer) clearInterval(pingTimer);
          pingTimer = setInterval(() => {
            if (ws && ws.readyState === WebSocket.OPEN) {
              if (Date.now() - lastPongTime > 45000) {
                ws.close();
                return;
              }
              lastPingTime = performance.now();
              ws.send("ping");
            }
          }, 15000);
        };
        ws.onmessage = (event) => {
          lastPongTime = Date.now();
          if (event.data === "pong") {
            if (lastPingTime > 0 && isMounted) {
              setWsLatencyMs(Math.max(1, Math.round(performance.now() - lastPingTime)));
            }
            return;
          }
          try {
            const payload = JSON.parse(event.data);
            if (payload.type === "initial_state") {
              if (payload.data?.status) setStatus(payload.data.status);
              if (payload.data?.agents) {
                const ag = payload.data.agents;
                if (ag.agents) setAgents(ag.agents);
                if (ag.active_model) setActiveModel(ag.active_model);
                if (ag.llm_connected !== undefined) setLlmConnected(Boolean(ag.llm_connected));
                if (ag.last_deliberation) setLastDeliberation(ag.last_deliberation);
              }
            } else if (payload.type === "agent_deliberation") {
              const delib: Deliberation = payload.data;
              setLastDeliberation(delib);
              setAgents((prev) =>
                prev.map((a) => {
                  if (a.name.includes("Macro") && delib.macro_regime) return { ...a, status: "ACTIVE", last_output: delib.macro_regime };
                  if (a.name.includes("Quant") && delib.quant_signal) return { ...a, status: "ACTIVE", last_output: delib.quant_signal };
                  if (a.name.includes("Risk") && delib.risk_decision) return { ...a, status: "ACTIVE", last_output: delib.risk_decision };
                  if (a.name.includes("Sniper") && delib.optimal_order_type) return { ...a, status: "ACTIVE", last_output: delib.optimal_order_type };
                  return a;
                })
              );
            } else if (payload.type === "trade_executed" || payload.type === "trade_closed") {
              fetchData();
            } else if (payload.type === "agents_status") {
              if (payload.data?.agents) setAgents(payload.data.agents);
              fetchData();
            } else if (payload.type === "api_rate_limit") {
              setStatus((prev) => ({
                ...prev,
                rate_limit_banned: true,
                rate_limit_banned_until: payload.data?.banned_until ?? prev.rate_limit_banned_until,
              }));
            } else if (payload.type === "order_error" && payload.data?.error) {
              showToastRef.current("warning", `Exchange order alert: ${String(payload.data.error)}`);
            } else if (payload.type === "emergency_panic") {
              const panicSym = payload.data?.symbol ? String(payload.data.symbol) : "ALL";
              const panicReason = String(payload.data?.reason || payload.data?.action || "Emergency position flatten triggered");
              showToastRef.current("error", `EMERGENCY PANIC (${panicSym}): ${panicReason}`);
              fetchData();
            } else if (payload.type === "kline_update" && payload.data?.price && payload.data?.symbol) {
              const tickPrice = Number(payload.data.price);
              const tickSymbol = String(payload.data.symbol);
              let changed = false;
              const updated = positionsRef.current.map((pos) => {
                if (pos.symbol === tickSymbol) {
                  changed = true;
                  const size = Number(pos.size || 0);
                  const entry = Number(pos.entry_price || 0);
                  const side = String(pos.side || "").toUpperCase();
                  const uPnl = side === "LONG" ? (tickPrice - entry) * size : (entry - tickPrice) * size;
                  return { ...pos, mark_price: tickPrice, unrealized_pnl: Number(uPnl.toFixed(4)) };
                }
                return pos;
              });
              if (changed) {
                const totalUnrealized = updated.reduce((acc, p) => acc + (Number(p.unrealized_pnl) || 0), 0);
                positionsRef.current = updated;
                setPositions(updated);
                setStatus((sPrev) => applyLiveMtMToStatus(sPrev, totalUnrealized));
              }
            }
          } catch {
            // ignore parse errors
          }
        };
        ws.onclose = () => {
          if (pingTimer) clearInterval(pingTimer);
          if (isMounted) {
            setWsConnected(false);
            reconnectTimer = setTimeout(connectWS, backoffDelay);
            backoffDelay = Math.min(backoffDelay * 1.5, 15000);
          }
        };
        ws.onerror = () => {
          if (ws) ws.close();
        };
      } catch {
        if (isMounted) {
          setWsConnected(false);
          reconnectTimer = setTimeout(connectWS, backoffDelay);
          backoffDelay = Math.min(backoffDelay * 1.5, 15000);
        }
      }
    };

    connectWS();

    return () => {
      isMounted = false;
      clearInterval(cooldownTicker);
      if (pingTimer) clearInterval(pingTimer);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (ws) ws.close();
    };
  }, [fetchData]);

  return {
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
  };
}
