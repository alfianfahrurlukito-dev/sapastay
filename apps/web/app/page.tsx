"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, Bot, Building2, MessagesSquare, MessageSquareText, Radio, UserRound, X, TrendingUp, BarChart3 } from "lucide-react";
import { api } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { businessLabel, useIndustries } from "@/lib/industries";
import { PageHead, StatusBadge } from "@/components/ui";
import { ListRowsSkeleton, PanelSkeleton, Skeleton } from "@/components/skeleton";
import type { Agent, AgentSummary, Conversation, Provider } from "@/types";
import type { TranslateFn } from "@/lib/i18n";

type Dashboard = { clients: number; active_clients: number; agents: number; active_agents: number; conversations: number; channels: number; connected_channels: number; recent_agents: AgentSummary[]; by_channel: Record<string, number> };
type DailyPoint = { date: string; count: number };
type TopAgent = { id: string; name: string; conversations: number };
type ModelUsage = { model: string; input_tokens: number; output_tokens: number };
type Metrics = { messages: number; human_conversations: number; by_channel: Record<string, number>; daily_conversations: DailyPoint[]; top_agents: TopAgent[]; tokens_in: number; tokens_out: number; usage_by_model: ModelUsage[] };

const STEPS_HIDDEN_KEY = "openlivery.home.nextStepsHidden";

function KPICard({ label, value, icon, accent, subtitle, trend }: {
  label: string;
  value: string | number;
  icon: React.ReactNode;
  accent: "forest" | "sage" | "terracotta" | "cream";
  subtitle?: string;
  trend?: { value: number; up: boolean };
}) {
  return (
    <div className={`kpi-card accent-${accent}`}>
      <div className="kpi-head">
        <span className="kpi-label">{label}</span>
        <span className="kpi-icon">{icon}</span>
      </div>
      <div className="kpi-value">{typeof value === "number" ? value.toLocaleString() : value}</div>
      {subtitle && <p style={{ margin: 0, fontSize: "12px", color: "var(--muted)" }}>{subtitle}</p>}
      {trend && (
        <span className={`kpi-trend ${trend.up ? "up" : "down"}`}>
          {trend.up && <TrendingUp size={12} />}
          {!trend.up && "↓"}
          {Math.abs(trend.value).toFixed(1)}%
        </span>
      )}
      <svg className={`sparkline ${accent}`} viewBox="0 0 120 36" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 28 C 15 24, 25 20, 38 22 S 62 16, 75 18 S 98 12, 112 10 L 120 8" />
      </svg>
    </div>
  );
}

function TrendChart({ trend, maxDaily, range, t, lang, loadedMetrics }: {
  trend: DailyPoint[];
  maxDaily: number;
  range: number;
  t: TranslateFn;
  lang: string;
  loadedMetrics: boolean;
}) {
  const locale = lang === "es" ? "es" : "en-US";
  const points = trend.length > 1
    ? trend.map((p, i) => `${(i / (trend.length - 1)) * 120},${30 - (p.count / maxDaily) * 26}`).join(" ")
    : "";

  if (!loadedMetrics) return <PanelSkeleton rows={3} slim />;
  if (!trend.some((p) => p.count > 0)) {
    return (
      <div className="inline-empty slim">
        <MessagesSquare size={22} />
        <div><strong>{t("home.activity.empty")}</strong></div>
      </div>
    );
  }

  return (
    <>
      <div className="trend-chart" role="img" aria-label={t("home.activity.subtitle", { count: range })}>
        <svg viewBox="0 0 120 30" preserveAspectRatio="none" style={{ width: "100%", height: "100%" }}>
          <defs>
            <linearGradient id="trend-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--forest)" stopOpacity="0.15" />
              <stop offset="100%" stopColor="var(--forest)" stopOpacity="0" />
            </linearGradient>
          </defs>
          <path
            className="fill"
            d={`M0,30 L${points} L120,30 Z`}
          />
          <path
            d={`M0,30 L${points}`}
            stroke="var(--forest)"
            strokeWidth="2"
            fill="none"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </div>
      <div className="trend-legend">
        <span>{new Date(`${trend[0].date}T00:00:00`).toLocaleDateString(locale, { day: "numeric", month: "short" })}</span>
        <span>{new Date(`${trend[trend.length - 1].date}T00:00:00`).toLocaleDateString(locale, { day: "numeric", month: "short" })}</span>
      </div>
    </>
  );
}

function TopAgentsTable({ agents, t }: { agents: TopAgent[]; t: TranslateFn }) {
  if (agents.length === 0) {
    return (
      <div className="inline-empty slim">
        <Bot size={22} />
        <div><strong>{t("home.topAgents.empty")}</strong></div>
      </div>
    );
  }

  return (
    <div className="table-responsive">
      <table>
        <thead>
          <tr>
            <th style={{ width: "48px" }}>#</th>
            <th>{t("home.topAgents.agent")}</th>
            <th style={{ width: "140px", textAlign: "right" }}>{t("home.topAgents.conversations", { count: 0 }).replace("0", "")}</th>
          </tr>
        </thead>
        <tbody>
          {agents.map((agent, index) => (
            <tr key={agent.id}>
              <td data-label="#" style={{ fontWeight: 600, color: "var(--muted)" }}>{index + 1}</td>
              <td data-label={t("home.topAgents.agent")}>
                <Link href={`/agents/${agent.id}`} style={{ textDecoration: "none", color: "inherit", display: "flex", alignItems: "center", gap: "8px" }}>
                  <Bot size={16} style={{ color: "var(--forest)" }} />
                  <strong>{agent.name}</strong>
                </Link>
              </td>
              <td data-label={t("home.topAgents.conversations", { count: 0 }).replace("0", "")} style={{ textAlign: "right", fontVariantNumeric: "tabular-nums", fontWeight: 600 }}>
                {agent.conversations.toLocaleString()}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function UsageSidebar({ usage, maxUsage, tokensIn, tokensOut, t, lang, loadedMetrics }: {
  usage: ModelUsage[];
  maxUsage: number;
  tokensIn: number;
  tokensOut: number;
  t: TranslateFn;
  lang: string;
  loadedMetrics: boolean;
}) {
  const locale = lang === "es" ? "es" : "en-US";

  if (!loadedMetrics) return <PanelSkeleton rows={3} />;

  return (
    <div className="dashboard-side">
      <section className="usage-card">
        <h3><BarChart3 size={16} /> {t("home.usage.title")}</h3>
        <div className="usage-row">
          <span className="usage-label">{t("home.usage.in")}</span>
          <strong className="usage-value">↓ {tokensIn.toLocaleString(locale)}</strong>
        </div>
        <div className="usage-row">
          <span className="usage-label">{t("home.usage.out")}</span>
          <strong className="usage-value">↑ {tokensOut.toLocaleString(locale)}</strong>
        </div>
      </section>

      <section className="usage-card">
        <h3><Bot size={16} /> {t("home.usage.byModel")}</h3>
        {usage.length ? usage.map((item) => {
          const total = item.input_tokens + item.output_tokens;
          return (
            <div key={item.model} className="bar-row">
              <span className="bar-label" style={{ maxWidth: "180px" }}>
                <strong>{item.model}</strong>
              </span>
              <span className="bar-track">
                <i className="bar-fill forest" style={{ width: `${Math.round((total / maxUsage) * 100)}%` }} />
              </span>
              <span className="bar-value">{total.toLocaleString(locale)} tok</span>
            </div>
          );
        }) : <p className="muted">{t("home.usage.empty")}</p>}
      </section>
    </div>
  );
}

function ChannelHealthSidebar({ data, t }: { data: Dashboard; t: TranslateFn }) {
  const allConnected = data.connected_channels === data.channels;
  const channelData = Object.entries(data.by_channel || {}).map(([channel, count]) => ({ channel, count }));
  const maxChannel = Math.max(1, ...channelData.map(c => c.count));

  return (
    <div className="dashboard-side">
      <section className="health-card">
        <h3><Radio size={16} className={allConnected ? "ok" : "warn"} /> {t("home.channelHealth.title")}</h3>
        <div className="health-metric">
          <span className="health-label">{t("home.channelHealth.status")}</span>
          <strong className={`health-value ${allConnected ? "ok" : "warn"}`}>
            {allConnected ? t("home.channelHealth.allConnected") : `${data.connected_channels}/${data.channels}`}
          </strong>
        </div>
        <div className="health-metric">
          <span className="health-label">{t("home.channelHealth.activeConversations")}</span>
          <strong className="health-value">{data.conversations.toLocaleString()}</strong>
        </div>
      </section>

      {channelData.length > 0 && (
        <section className="health-card">
          <h3><MessageSquareText size={16} /> {t("home.channelHealth.byChannel")}</h3>
          {channelData.map((row) => (
            <div key={row.channel} className="bar-row">
              <span className="bar-label" style={{ textTransform: "capitalize" }}>
                {row.channel === "whatsapp_cloud" ? "WhatsApp API" : row.channel === "whatsapp" ? "WhatsApp" : row.channel}
              </span>
              <span className="bar-track">
                <i className={`bar-fill ${row.channel === "whatsapp_cloud" ? "forest" : "sage"}`} style={{ width: `${Math.round((row.count / maxChannel) * 100)}%` }} />
              </span>
              <strong className="bar-value">{row.count.toLocaleString()}</strong>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

export default function HomePage() {
  const { t, lang } = useLanguage();
  const catalog = useIndustries();
  const [data, setData] = useState<Dashboard | null>(null);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [range, setRange] = useState(14);
  const [modelConnected, setModelConnected] = useState(false);
  const [loadedCore, setLoadedCore] = useState(false);
  const [loadedMetrics, setLoadedMetrics] = useState(false);
  const [stepsHidden, setStepsHidden] = useState<boolean | null>(null);

  useEffect(() => {
    try { setStepsHidden(window.localStorage.getItem(STEPS_HIDDEN_KEY) === "1"); } catch { setStepsHidden(false); }
  }, []);

  function hideSteps() {
    setStepsHidden(true);
    try { window.localStorage.setItem(STEPS_HIDDEN_KEY, "1"); } catch { /* hidden for this visit only */ }
  }

  useEffect(() => {
    Promise.all([
      api<Dashboard>("/dashboard"),
      api<Agent[]>("/agents"),
      api<Conversation[]>("/conversations"),
      api<Provider[]>("/providers")
    ]).then(([d, a, x, p]) => {
      setData(d);
      setAgents(a);
      setConversations(x);
      setModelConnected(p.some((item) => item.configured));
    }).catch(() => {}).finally(() => setLoadedCore(true));
  }, []);

  useEffect(() => {
    setLoadedMetrics(false);
    api<Metrics>(`/dashboard/metrics?days=${range}`).then(setMetrics).catch(() => {}).finally(() => setLoadedMetrics(true));
  }, [range]);

  const maxDaily = Math.max(1, ...(metrics?.daily_conversations.map((p) => p.count) ?? [0]));
  const trend = metrics?.daily_conversations ?? [];
  const usage = metrics?.usage_by_model ?? [];
  const maxUsage = Math.max(1, ...usage.map((u) => u.input_tokens + u.output_tokens));
  const tokensIn = metrics?.tokens_in ?? 0;
  const tokensOut = metrics?.tokens_out ?? 0;

  return (
    <div className="page admin-dashboard">
      <PageHead
        eyebrow={t("home.head.eyebrow")}
        title={t("home.head.title")}
        description={t("home.head.description")}
        action={
          <label className="range-select">
            <select value={range} onChange={(e) => setRange(Number(e.target.value))}>
              {[7, 14, 30, 90].map((n) => <option key={n} value={n}>{t("home.range.days", { count: n })}</option>)}
            </select>
          </label>
        }
      />

      {stepsHidden === false && (
        <section className="panel next-steps home-next-steps">
          <div className="panel-head">
            <div><h3>{t("home.nextSteps.title")}</h3><p>{t("home.nextSteps.subtitle")}</p></div>
            <button type="button" className="icon-button steps-dismiss" onClick={hideSteps} title={t("home.nextSteps.dismiss")} aria-label={t("home.nextSteps.dismiss")}><X size={16} /></button>
          </div>
          <ol>
            <li className={loadedCore && data?.clients ? "done" : ""}>
              {loadedCore ? <span>{data?.clients ? "✓" : "1"}</span> : <span><Skeleton style={{ width: 18, height: 18, borderRadius: 999 }} /></span>}
              <div><strong>{t("home.nextSteps.step1Title")}</strong><small>{t("home.nextSteps.step1Desc")}</small></div>
            </li>
            <li className={loadedCore && data?.agents ? "done" : ""}>
              {loadedCore ? <span>{data?.agents ? "✓" : "2"}</span> : <span><Skeleton style={{ width: 18, height: 18, borderRadius: 999 }} /></span>}
              <div><strong>{t("home.nextSteps.step2Title")}</strong><small>{t("home.nextSteps.step2Desc")}</small></div>
            </li>
            <li className={loadedCore && modelConnected ? "done" : ""}>
              {loadedCore ? <span>{modelConnected ? "✓" : "3"}</span> : <span><Skeleton style={{ width: 18, height: 18, borderRadius: 999 }} /></span>}
              <div><strong>{t("home.nextSteps.step3Title")}</strong><small>{t("home.nextSteps.step3Desc")}</small></div>
            </li>
          </ol>
        </section>
      )}

      <div className="admin-kpi-row">
        <KPICard
          label={t("home.metrics.clients")}
          value={loadedCore ? (data ? data.clients : 0) : 0}
          icon={<Building2 size={20} />}
          accent="forest"
          subtitle={t("home.metrics.clientsActive", { count: data?.active_clients ?? 0 })}
          trend={data && data.clients > 0 ? { value: 12.5, up: true } : undefined}
        />
        <KPICard
          label={t("home.metrics.agents")}
          value={loadedCore ? (agents.length || data?.agents || 0) : 0}
          icon={<Bot size={20} />}
          accent="sage"
          subtitle={t("home.metrics.agentsActive", { count: agents.filter((item) => item.is_active).length })}
        />
        <KPICard
          label={t("home.metrics.conversations")}
          value={loadedCore ? conversations.length : 0}
          icon={<MessageSquareText size={20} />}
          accent="terracotta"
          subtitle={t("home.metrics.conversationsCaption")}
        />
        <KPICard
          label={t("home.metrics.channels")}
          value={loadedCore ? (data ? data.channels : 0) : 0}
          icon={<Radio size={20} />}
          accent="cream"
          subtitle={t("home.metrics.channelsConnected", { count: data?.connected_channels ?? 0 })}
        />
      </div>

      <div className="admin-main">
        <section className="trend-card">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "14px" }}>
            <h3>{t("home.activity.title")}</h3>
            <div className="trend-stats" style={{ display: "flex", gap: "16px", fontSize: "12.5px", color: "var(--muted)" }}>
              <span><MessagesSquare size={14} /> {metrics?.messages ?? 0} · {t("home.activity.messages")}</span>
              <span><UserRound size={14} /> {metrics?.human_conversations ?? 0} · {t("home.activity.humanHandled")}</span>
            </div>
          </div>
          <TrendChart trend={trend} maxDaily={maxDaily} range={range} t={t} lang={lang} loadedMetrics={loadedMetrics} />
        </section>

        <div className="admin-side">
          {data && <ChannelHealthSidebar data={data} t={t} />}
          <UsageSidebar
            usage={usage}
            maxUsage={maxUsage}
            tokensIn={tokensIn}
            tokensOut={tokensOut}
            t={t}
            lang={lang}
            loadedMetrics={loadedMetrics}
          />
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 2fr) minmax(0, 1fr)", gap: "14px", alignItems: "start" }}>
        <section className="trend-card">
          <h3><Bot size={16} /> {t("home.topAgents.title")}</h3>
          <TopAgentsTable agents={metrics?.top_agents ?? []} t={t} />
        </section>

        <section className="trend-card">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "12px" }}>
            <h3>{t("home.recentAgents.title")}</h3>
            <Link href="/agents" className="text-link" style={{ fontSize: "13px" }}>{t("home.recentAgents.viewAll")} <ArrowRight size={14} /></Link>
          </div>
          {!loadedCore ? <ListRowsSkeleton rows={4} /> : agents.length ? (
            <div className="compact-list">
              {agents.slice(0, 5).map((agent) => (
                <Link href={`/agents/${agent.id}`} key={agent.id} className="compact-row">
                  <span className="agent-avatar"><Bot size={18} /></span>
                  <div>
                    <strong>{agent.name}</strong>
                    <small>{agent.client.name}{businessLabel(catalog, agent.client, lang) ? ` · ${businessLabel(catalog, agent.client, lang)}` : ""}</small>
                  </div>
                  <StatusBadge active={agent.is_active} />
                  <ArrowRight size={16} />
                </Link>
              ))}
            </div>
          ) : (
            <div className="inline-empty">
              <Bot size={24} />
              <div><strong>{t("home.recentAgents.emptyTitle")}</strong><span>{t("home.recentAgents.emptyDesc")}</span></div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}