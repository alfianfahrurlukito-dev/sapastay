"use client";

import { useEffect, useState, useMemo } from "react";
import Link from "next/link";
import {
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  CheckCircle2,
  LoaderCircle,
  MessageCircle,
  MessageSquare,
  MessagesSquare,
  Users,
  Search,
} from "lucide-react";
import { Alert } from "@/components/ui";
import { ChannelIcon, channelLabel } from "@/lib/channels";
import { fetchDashboard, messageFrom, type PortalDashboard, type PortalDashboardMetric } from "@/lib/api";
import { useLanguage, useT, type I18nKey, type TranslateFn } from "@/lib/i18n";

function MetricCard({ label, metric, icon, accent }: {
  label: string;
  metric: PortalDashboardMetric;
  icon: React.ReactNode;
  accent: "forest" | "sage" | "terracotta" | "cream";
}) {
  const up = metric.growth_pct !== null && metric.growth_pct > 0;
  const down = metric.growth_pct !== null && metric.growth_pct < 0;
  const trendValue = metric.growth_pct !== null ? Math.abs(metric.growth_pct).toLocaleString(undefined, { maximumFractionDigits: 1 }) + "%" : null;

  return (
    <div className={`kpi-card accent-${accent}`}>
      <div className="kpi-head">
        <span className="kpi-label">{label}</span>
        <span className="kpi-icon">{icon}</span>
      </div>
      <div className="kpi-value">{metric.total.toLocaleString()}</div>
      {metric.growth_pct !== null && (
        <span className={`kpi-trend ${up ? "up" : down ? "down" : "neutral"}`}>
          {up && <ArrowUpRight size={12} />}
          {down && <ArrowDownRight size={12} />}
          {trendValue}
        </span>
      )}
    </div>
  );
}

function StatusBadge({ status, t }: { status: string; t: TranslateFn }) {
  const statusMap: Record<string, { className: string; labelKey: I18nKey }> = {
    open: { className: "badge-ok", labelKey: "portal.dashboard.status.open" },
    pending: { className: "badge-warn", labelKey: "portal.dashboard.status.pending" },
    closed: { className: "badge-neutral", labelKey: "portal.dashboard.status.closed" },
    snoozed: { className: "badge-neutral", labelKey: "portal.dashboard.status.snoozed" },
    bot: { className: "badge-ok", labelKey: "portal.dashboard.status.bot" },
    human: { className: "badge-warn", labelKey: "portal.dashboard.status.human" },
    unassigned: { className: "badge-err", labelKey: "portal.dashboard.status.unassigned" },
  };
  const config = statusMap[status.toLowerCase()];
  return <span className={`badge ${config ? config.className : "badge-neutral"}`}>{config ? t(config.labelKey) : status}</span>;
}

function ConversationTable({ conversations, slug, t, lang, filter }: {
  conversations: PortalDashboard["recent"];
  slug: string;
  t: TranslateFn;
  lang: string;
  filter: string;
}) {
  const filtered = useMemo(() => conversations.filter(c =>
    c.title.toLowerCase().includes(filter.toLowerCase()) ||
    c.preview.toLowerCase().includes(filter.toLowerCase())
  ), [conversations, filter]);

  const when = (iso: string | null) => {
    if (!iso) return "";
    const d = new Date(iso);
    const today = new Date();
    const sameDay = d.toDateString() === today.toDateString();
    return sameDay
      ? d.toLocaleTimeString(lang === "es" ? "es" : "en", { hour: "2-digit", minute: "2-digit" })
      : d.toLocaleDateString(lang === "es" ? "es" : "en", { day: "numeric", month: "short" });
  };

  if (filtered.length === 0) {
    return <p className="muted" style={{ padding: "24px", textAlign: "center" }}>{t("portal.dashboard.recent.empty")}</p>;
  }

  return (
    <div className="table-responsive">
      <table>
        <thead>
          <tr>
            <th>{t("portal.dashboard.table.contact")}</th>
            <th>{t("portal.dashboard.table.preview")}</th>
            <th>{t("portal.dashboard.table.channel")}</th>
            <th>{t("portal.dashboard.table.status")}</th>
            <th>{t("portal.dashboard.table.updated")}</th>
          </tr>
        </thead>
        <tbody>
          {filtered.map((row) => (
            <tr key={row.id}>
              <td data-label={t("portal.dashboard.table.contact")}>
                <Link href={`/portal/${slug}/inbox/${row.id}`} style={{ textDecoration: "none", color: "inherit", display: "flex", alignItems: "center", gap: "8px" }}>
                  <span className="dash-recent-avatar"><ChannelIcon channel={row.channel} /></span>
                  <strong>{row.title}</strong>
                  {row.unread && <span className="dash-unread" />}
                </Link>
              </td>
              <td data-label={t("portal.dashboard.table.preview")} style={{ maxWidth: "300px" }}>
                <span style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", display: "block", color: "var(--muted)" }}>{row.preview}</span>
              </td>
              <td data-label={t("portal.dashboard.table.channel")}>
                <ChannelIcon channel={row.channel} />
                <span style={{ marginLeft: "6px" }}>{channelLabel(row.channel, t)}</span>
              </td>
              <td data-label={t("portal.dashboard.table.status")}>
                <StatusBadge status={row.status || "open"} t={t} />
              </td>
              <td data-label={t("portal.dashboard.table.updated")} style={{ whiteSpace: "nowrap", color: "var(--subtle)", fontSize: "12px" }}>
                {when(row.updated_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function HealthSidebar({ data, t }: { data: PortalDashboard; t: TranslateFn }) {
  const allConnected = data.channels_total > 0 && data.channels_connected === data.channels_total;
  const topChannelMax = Math.max(1, ...data.top_channels.map((row) => row.conversations));

  return (
    <div className="dashboard-side">
      <section className="health-card">
        <h3><CheckCircle2 size={16} className={allConnected ? "ok" : "warn"} /> {t("portal.dashboard.right.channel_health")}</h3>
        <div className="health-metric">
          <span className="health-label">{t("portal.dashboard.right.status")}</span>
          <strong className={`health-value ${allConnected ? "ok" : "warn"}`}>
            {allConnected ? t("portal.dashboard.right.connected") : `${data.channels_connected}/${data.channels_total}`}
          </strong>
        </div>
        <div className="health-metric">
          <span className="health-label">{t("portal.dashboard.right.delivery_rate")}</span>
          <strong className="health-value ok">
            {data.delivery_rate !== null
              ? `${data.delivery_rate.toLocaleString(undefined, { maximumFractionDigits: 1 })}%`
              : "—"}
          </strong>
        </div>
      </section>

      <section className="health-card">
        <h3><MessageCircle size={16} /> {t("portal.dashboard.right.top_channels")}</h3>
        {data.top_channels.length ? data.top_channels.map((row) => (
          <div key={row.channel} className="bar-row">
            <span className="bar-label">
              <ChannelIcon channel={row.channel} />
              {channelLabel(row.channel, t)}
            </span>
            <span className="bar-track">
              <i className={`bar-fill ${row.channel === "whatsapp_cloud" ? "forest" : row.channel === "whatsapp" ? "sage" : "terracotta"}`}
                 style={{ width: `${Math.round((row.conversations / topChannelMax) * 100)}%` }} />
            </span>
            <strong className="bar-value">{row.conversations.toLocaleString()}</strong>
          </div>
        )) : <p className="muted">{t("portal.dashboard.recent.empty")}</p>}
      </section>
    </div>
  );
}

export function DashboardView({ slug }: { slug: string }) {
  const t = useT();
  const { lang } = useLanguage();
  const [data, setData] = useState<PortalDashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");

  useEffect(() => {
    let cancelled = false;
    fetchDashboard(slug)
      .then((info) => { if (!cancelled) setData(info); })
      .catch((err) => { if (!cancelled) setError(messageFrom(err)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    const id = setInterval(() => {
      fetchDashboard(slug).then((info) => { if (!cancelled) setData(info); }).catch(() => {});
    }, 30000);
    return () => { cancelled = true; clearInterval(id); };
  }, [slug]);

  if (loading) return <div className="portal-loader"><LoaderCircle className="spin" /> {t("portal.loader.loading")}</div>;
  if (!data) return error ? <Alert>{error}</Alert> : null;

  return (
    <div className="portal-dashboard-new">
      <div className="kpi-grid">
        <MetricCard
          label={t("portal.dashboard.card.conversations")}
          metric={data.conversations}
          icon={<MessagesSquare size={16} />}
          accent="forest"
        />
        <MetricCard
          label={t("portal.dashboard.card.messages_sent")}
          metric={data.messages_sent}
          icon={<MessageSquare size={16} />}
          accent="sage"
        />
        <MetricCard
          label={t("portal.dashboard.card.active_contacts")}
          metric={data.active_contacts}
          icon={<Users size={16} />}
          accent="terracotta"
        />
        <MetricCard
          label={t("portal.dashboard.card.response_rate")}
          metric={data.response_rate}
          icon={<BarChart3 size={16} />}
          accent="cream"
        />
      </div>

      <div className="dashboard-columns">
        <div className="dashboard-main">
          <div className="portal-recent-head">
            <h2 style={{ margin: 0, fontSize: "16px", fontWeight: 600 }}>{t("portal.dashboard.recent.title")}</h2>
            <div className="portal-recent-search">
              <Search size={16} style={{ position: "absolute", left: "10px", top: "50%", transform: "translateY(-50%)", color: "var(--muted)" }} />
              <input
                type="text"
                placeholder={t("portal.dashboard.table.search_placeholder")}
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                style={{
                  padding: "8px 12px 8px 36px",
                  border: "1px solid var(--line)",
                  borderRadius: "8px",
                  background: "var(--surface)",
                  color: "var(--ink)",
                  fontSize: "13px",
                  width: "100%",
                  outline: "none",
                }}
              />
            </div>
          </div>
          <ConversationTable
            conversations={data.recent}
            slug={slug}
            t={t}
            lang={lang}
            filter={filter}
          />
          <Link href={`/portal/${slug}/inbox`} className="dash-view-all" style={{ marginTop: "16px" }}>
            › {t("portal.dashboard.recent.view_all")}
          </Link>
        </div>

        <HealthSidebar data={data} t={t} />
      </div>
    </div>
  );
}