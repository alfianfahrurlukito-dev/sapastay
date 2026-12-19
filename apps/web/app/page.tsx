"use client";

import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { ArrowRight, BarChart3, Bot, Building2, MessageSquareText, MessagesSquare, Radio, UserRound, X } from "lucide-react";
import { api } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { businessLabel, useIndustries } from "@/lib/industries";
import { ChannelIcon, channelLabel } from "@/lib/channels";
import { PageHead, StatusBadge } from "@/components/ui";
import { ListRowsSkeleton, PanelSkeleton, Skeleton } from "@/components/skeleton";
import type { Agent, Provider } from "@/types";
import type { TranslateFn } from "@/lib/i18n";

type Dashboard = { clients: number; active_clients: number; agents: number; active_agents: number; conversations: number; channels: number; connected_channels: number; by_channel: Record<string, number> };
type DailyPoint = { date: string; count: number };
type TopAgent = { id: string; name: string; conversations: number };
type ModelUsage = { model: string; input_tokens: number; output_tokens: number };
type Metrics = { messages: number; human_conversations: number; by_channel: Record<string, number>; daily_conversations: DailyPoint[]; top_agents: TopAgent[]; tokens_in: number; tokens_out: number; usage_by_model: ModelUsage[] };

const STEPS_HIDDEN_KEY = "openlivery.home.nextStepsHidden";

function KPICard({ label, value, icon, accent, subtitle }: {
  label: string;
  value: string | number;
  icon: React.ReactNode;
  accent: "forest" | "sage" | "terracotta" | "cream";
  subtitle?: string;
}) {
  return (
    <div className={`kpi-card accent-${accent}`}>
      <div className="kpi-head">
        <span className="kpi-label">{label}</span>
        <span className="kpi-icon">{icon}</span>
      </div>
      <div className="kpi-value">{typeof value === "number" ? value.toLocaleString() : value}</div>
      {subtitle && <p className="kpi-sub">{subtitle}</p>}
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
  const gradientId = `activity-${useId().replace(/:/g, "")}`;
  const locale = lang === "es" ? "es" : "en-US";

  if (!loadedMetrics) return <PanelSkeleton rows={3} slim />;
  if (!trend.some((p) => p.count > 0)) {
    return (
      <div className="inline-empty slim">
        <MessagesSquare size={22} />
        <div><strong>{t("home.activity.empty")}</strong></div>
      </div>
    );
  }

  const width = 600;
  const height = 180;
  const top = 16;
  const bottom = 158;
  const max = Math.max(1, maxDaily);
  const yFor = (count: number) => bottom - (count / max) * (bottom - top);
  const coords = trend.length > 1
    ? trend.map((point, index) => ({ x: (index / (trend.length - 1)) * width, y: yFor(point.count) }))
    : [{ x: 0, y: yFor(trend[0]?.count ?? 0) }, { x: width, y: yFor(trend[0]?.count ?? 0) }];
  // A smooth line: each segment bends through its midpoint, so spikes stay soft.
  const linePath = coords.reduce((path, point, index) => {
    if (index === 0) return `M${point.x.toFixed(2)},${point.y.toFixed(2)}`;
    const previous = coords[index - 1];
    const midX = ((previous.x + point.x) / 2).toFixed(2);
    return `${path} C${midX},${previous.y.toFixed(2)} ${midX},${point.y.toFixed(2)} ${point.x.toFixed(2)},${point.y.toFixed(2)}`;
  }, "");
  const areaPath = `${linePath} L${width},${height} L0,${height} Z`;
  const guides = [top, (top + bottom) / 2, bottom];

  return (
    <>
      <div className="activity-chart" role="img" aria-label={t("home.activity.subtitle", { count: range })}>
        <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" aria-hidden="true">
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" className="activity-stop-start" stopOpacity="0.2" />
              <stop offset="100%" className="activity-stop-end" stopOpacity="0" />
            </linearGradient>
          </defs>
          {guides.map((y) => (
            <line key={y} className="activity-grid" x1="0" x2={width} y1={y} y2={y} vectorEffect="non-scaling-stroke" />
          ))}
          <path className="activity-area" d={areaPath} fill={`url(#${gradientId})`} />
          <path className="activity-line" d={linePath} vectorEffect="non-scaling-stroke" />
        </svg>
      </div>
      <div className="activity-legend">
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

  const column = t("home.topAgents.conversationsColumn");

  return (
    <div className="table-responsive">
      <table>
        <thead>
          <tr>
            <th style={{ width: "48px" }}>#</th>
            <th>{t("home.topAgents.agent")}</th>
            <th style={{ width: "140px", textAlign: "right" }}>{column}</th>
          </tr>
        </thead>
        <tbody>
          {agents.map((agent, index) => (
            <tr key={agent.id}>
              <td data-label="#" className="rank-num">{index + 1}</td>
              <td data-label={t("home.topAgents.agent")}>
                <Link href={`/agents/${agent.id}`} style={{ textDecoration: "none", color: "inherit", display: "flex", alignItems: "center", gap: "8px" }}>
                  <Bot size={16} style={{ color: "var(--forest)" }} />
                  <strong>{agent.name}</strong>
                </Link>
              </td>
              <td data-label={column} style={{ textAlign: "right", fontVariantNumeric: "tabular-nums", fontWeight: 600 }}>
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
        <div className="usage-metric">
          <span className="usage-label">{t("home.usage.in")}</span>
          <span className="usage-value">{tokensIn.toLocaleString(locale)}</span>
        </div>
        <div className="usage-metric">
          <span className="usage-label">{t("home.usage.out")}</span>
          <span className="usage-value">{tokensOut.toLocaleString(locale)}</span>
        </div>
      </section>

      <section className="usage-card">
        <h3><Bot size={16} /> {t("home.usage.byModel")}</h3>
        {usage.length ? usage.map((item) => {
          const total = item.input_tokens + item.output_tokens;
          return (
            <div key={item.model} className="bar-row">
              <span className="bar-label" style={{ maxWidth: "180px" }}>
                <strong title={item.model}>{item.model}</strong>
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
  const allConnected = data.channels > 0 && data.connected_channels === data.channels;
  const channelData = Object.entries(data.by_channel || {}).map(([channel, count]) => ({ channel, count }));
  const maxChannel = Math.max(1, ...channelData.map((entry) => entry.count));
  const statusLabel = allConnected
    ? t("home.channelHealth.allConnected")
    : data.channels === 0
      ? t("home.channelHealth.noChannels")
      : t("home.channelHealth.connectedOf", { connected: data.connected_channels, total: data.channels });

  return (
    <div className="dashboard-side">
      <section className="health-card">
        <h3><Radio size={16} className={allConnected ? "ok" : "warn"} /> {t("home.channelHealth.title")}</h3>
        <div className="health-metric">
          <span className="health-label">{t("home.channelHealth.status")}</span>
          <strong className={`health-value ${allConnected ? "ok" : "warn"}`}>{statusLabel}</strong>
        </div>
        <div className="health-metric">
          <span className="health-label">{t("home.channelHealth.totalConversations")}</span>
          <strong className="health-value">{data.conversations.toLocaleString()}</strong>
        </div>
      </section>

      {channelData.length > 0 && (
        <section className="health-card">
          <h3><MessageSquareText size={16} /> {t("home.channelHealth.byChannel")}</h3>
          {channelData.map((row) => (
            <div key={row.channel} className="bar-row">
              <span className="bar-label">
                <ChannelIcon channel={row.channel} />
                {channelLabel(row.channel, t)}
              </span>
              <span className="bar-track">
                <i
                  className={`bar-fill ${row.channel === "whatsapp_cloud" ? "forest" : row.channel === "whatsapp" ? "sage" : "terracotta"}`}
                  style={{ width: `${Math.round((row.count / maxChannel) * 100)}%` }}
                />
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
    let cancelled = false;
    // Each request settles on its own: one failing endpoint (for example a
    // stored provider key that cannot be decrypted) must not blank the rest.
    Promise.allSettled([
      api<Dashboard>("/dashboard"),
      api<Agent[]>("/agents"),
      api<Provider[]>("/providers"),
    ]).then(([dashboardResult, agentsResult, providersResult]) => {
      if (cancelled) return;
      if (dashboardResult.status === "fulfilled") setData(dashboardResult.value);
      if (agentsResult.status === "fulfilled") setAgents(agentsResult.value);
      setModelConnected(providersResult.status === "fulfilled" && providersResult.value.some((item) => item.configured));
      setLoadedCore(true);
    });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoadedMetrics(false);
    api<Metrics>(`/dashboard/metrics?days=${range}`)
      .then((value) => { if (!cancelled) setMetrics(value); })
      .catch(() => { if (!cancelled) setMetrics(null); })
      .finally(() => { if (!cancelled) setLoadedMetrics(true); });
    return () => { cancelled = true; };
  }, [range]);

  const maxDaily = Math.max(1, ...(metrics?.daily_conversations.map((p) => p.count) ?? [0]));
  const trend = metrics?.daily_conversations ?? [];
  const usage = metrics?.usage_by_model ?? [];
  const maxUsage = Math.max(1, ...usage.map((u) => u.input_tokens + u.output_tokens));
  const tokensIn = metrics?.tokens_in ?? 0;
  const tokensOut = metrics?.tokens_out ?? 0;
  const activeAgents = data ? data.active_agents : agents.filter((item) => item.is_active).length;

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
            <li className={loadedCore && (data?.agents || agents.length) ? "done" : ""}>
              {loadedCore ? <span>{(data?.agents || agents.length) ? "✓" : "2"}</span> : <span><Skeleton style={{ width: 18, height: 18, borderRadius: 999 }} /></span>}
              <div><strong>{t("home.nextSteps.step2Title")}</strong><small>{t("home.nextSteps.step2Desc")}</small></div>
            </li>
            <li className={loadedCore && modelConnected ? "done" : ""}>
              {loadedCore ? <span>{modelConnected ? "✓" : "3"}</span> : <span><Skeleton style={{ width: 18, height: 18, borderRadius: 999 }} /></span>}
              <div><strong>{t("home.nextSteps.step3Title")}</strong><small>{t("home.nextSteps.step3Desc")}</small></div>
            </li>
            <li className={loadedCore && modelConnected ? "done" : ""}>
              {loadedCore ? <span>{modelConnected ? "✓" : "4"}</span> : <span><Skeleton style={{ width: 18, height: 18, borderRadius: 999 }} /></span>}
              <div onClick={() => window.location.href = '/agents'}
                   className="pointer-events cursor-pointer"
                   style={{ padding: '8px 0', fontSize: '0.875rem' }}>
                <strong>{t("home.nextSteps.step4Title")}</strong><small>{t("home.nextSteps.step4Desc")}</small>
              </div>
            </li>
          </ol>
        </section>
      )}

      <div className="admin-kpi-row">
        <KPICard
          label={t("home.metrics.clients")}
          value={loadedCore ? (data?.clients ?? 0) : 0}
          icon={<Building2 size={20} />}
          accent="forest"
          subtitle={t("home.metrics.clientsActive", { count: data?.active_clients ?? 0 })}
        />
        <KPICard
          label={t("home.metrics.agents")}
          value={loadedCore ? (data?.agents ?? agents.length) : 0}
          icon={<Bot size={20} />}
          accent="sage"
          subtitle={t("home.metrics.agentsActive", { count: activeAgents })}
        />
        <KPICard
          label={t("home.metrics.conversations")}
          value={loadedCore ? (data?.conversations ?? 0) : 0}
          icon={<MessageSquareText size={20} />}
          accent="terracotta"
          subtitle={t("home.metrics.conversationsCaption")}
        />
        <KPICard
          label={t("home.metrics.channels")}
          value={loadedCore ? (data?.channels ?? 0) : 0}
          icon={<Radio size={20} />}
          accent="cream"
          subtitle={t("home.metrics.channelsConnected", { count: data?.connected_channels ?? 0 })}
        />
      </div>

      <div className="admin-main">
        <section className="trend-card">
          <div className="card-head">
            <h3>{t("home.activity.title")}</h3>
            <div className="activity-stats">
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

      <div className="admin-lower">
        <section className="trend-card">
          <h3><Bot size={16} /> {t("home.topAgents.title")}</h3>
          <TopAgentsTable agents={metrics?.top_agents ?? []} t={t} />
        </section>

        <section className="trend-card">
          <div className="card-head">
            <h3>{t("home.recentAgents.title")}</h3>
            <Link href="/agents" className="text-link">{t("home.recentAgents.viewAll")} <ArrowRight size={14} /></Link>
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
