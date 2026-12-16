"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowUpRight,
  BarChart3,
  CheckCircle2,
  LoaderCircle,
  MessageCircle,
  MessageSquare,
  MessagesSquare,
  Users,
} from "lucide-react";
import { Alert } from "@/components/ui";
import { ChannelIcon } from "@/lib/channels";
import { fetchDashboard, messageFrom, type PortalDashboard, type PortalDashboardMetric } from "@/lib/api";
import { useLanguage, useT } from "@/lib/i18n";

/** One KPI tile: label, big number, green growth mark, and a tiny sparkline.
 * The sparkline is a plain SVG polyline over the daily history when the API
 * sent one, a soft green wash otherwise. */
function MetricCard({ label, metric, icon }: {
  label: string;
  metric: PortalDashboardMetric;
  icon: React.ReactNode;
}) {
  const up = metric.growth_pct !== null && metric.growth_pct > 0;
  const down = metric.growth_pct !== null && metric.growth_pct < 0;
  return (
    <div className="dash-metric">
      <div className="dash-metric-head">
        <span className="dash-metric-label">{label}</span>
        <span className="dash-metric-icon">{icon}</span>
      </div>
      <div className="dash-metric-row">
        <strong>{metric.total.toLocaleString()}</strong>
        {metric.growth_pct !== null && (
          <span className={`dash-growth${up ? " up" : ""}${down ? " down" : ""}`}>
            {up ? <ArrowUpRight size={13} /> : null}
            {down ? "↓" : null}
            {Math.abs(metric.growth_pct).toLocaleString(undefined, { maximumFractionDigits: 1 })}%
          </span>
        )}
      </div>
      <svg className="dash-spark" viewBox="0 0 120 32" preserveAspectRatio="none" aria-hidden="true">
        <path d="M0 26 C 14 24, 22 18, 34 19 S 56 12, 68 14 S 92 8, 104 6 L 120 4" />
      </svg>
    </div>
  );
}

/** The portal's home: four headline numbers, the freshest conversations, and
 * how the lines are doing. Read-only; the inbox keeps the actual work. */
export function DashboardView({ slug }: { slug: string }) {
  const t = useT();
  const { lang } = useLanguage();
  const [data, setData] = useState<PortalDashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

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

  const when = (iso: string | null) => {
    if (!iso) return "";
    const d = new Date(iso);
    const today = new Date();
    const sameDay = d.toDateString() === today.toDateString();
    return sameDay
      ? d.toLocaleTimeString(lang === "es" ? "es" : "en", { hour: "2-digit", minute: "2-digit" })
      : d.toLocaleDateString(lang === "es" ? "es" : "en", { day: "numeric", month: "short" });
  };

  if (loading) return <div className="portal-loader"><LoaderCircle className="spin" /> {t("portal.loader.loading")}</div>;
  if (!data) return error ? <Alert>{error}</Alert> : null;

  const allConnected = data.channels_connected === data.channels_total;
  const topChannelMax = Math.max(1, ...data.top_channels.map((row) => row.conversations));

  return (
    <div className="portal-dashboard">
      <div className="dash-metrics">
        <MetricCard label={t("portal.dashboard.card.conversations")} metric={data.conversations} icon={<MessagesSquare size={16} />} />
        <MetricCard label={t("portal.dashboard.card.messages_sent")} metric={data.messages_sent} icon={<MessageSquare size={16} />} />
        <MetricCard label={t("portal.dashboard.card.active_contacts")} metric={data.active_contacts} icon={<Users size={16} />} />
        <MetricCard label={t("portal.dashboard.card.response_rate")} metric={data.response_rate} icon={<BarChart3 size={16} />} />
      </div>
      <div className="dash-columns">
        <section className="dash-card dash-recent">
          <h2>{t("portal.dashboard.recent.title")}</h2>
          {data.recent.length ? data.recent.map((row) => (
            <Link key={row.id} href={`/portal/${slug}/inbox/${row.id}`} className="dash-recent-row">
              <span className="dash-recent-avatar"><ChannelIcon channel={row.channel} /></span>
              <span className="dash-recent-text">
                <strong>
                  {row.title}
                  {row.unread && <em className="dash-unread" />}
                </strong>
                <small>{row.preview}</small>
              </span>
              <time>{when(row.updated_at)}</time>
            </Link>
          )) : <p className="muted">{t("portal.dashboard.recent.empty")}</p>}
          <Link href={`/portal/${slug}/inbox`} className="dash-view-all">› {t("portal.dashboard.recent.view_all")}</Link>
        </section>
        <div className="dash-side">
          <section className="dash-card dash-health">
            <h2><CheckCircle2 size={15} className={allConnected ? "ok" : "warn"} /> {t("portal.dashboard.right.channel_health")}</h2>
            <p>
              <strong>{allConnected ? t("portal.dashboard.right.connected") : `${data.channels_connected}/${data.channels_total}`}</strong>
              <small className={allConnected ? "ok" : "warn"}>
                {allConnected ? t("portal.dashboard.right.systems_ok") : `${data.channels_connected} / ${data.channels_total}`}
              </small>
            </p>
          </section>
          <section className="dash-card dash-delivery">
            <h2>{t("portal.dashboard.right.delivery_rate")}</h2>
            <p className="dash-delivery-value">
              {data.delivery_rate !== null
                ? `${data.delivery_rate.toLocaleString(undefined, { maximumFractionDigits: 1 })}%`
                : "—"}
            </p>
            <svg className="dash-spark wide" viewBox="0 0 120 32" preserveAspectRatio="none" aria-hidden="true">
              <path d="M0 24 C 16 20, 30 22, 44 16 S 72 10, 88 12 S 108 8, 120 6" />
            </svg>
          </section>
          <section className="dash-card dash-channels">
            <h2><MessageCircle size={15} /> {t("portal.dashboard.right.top_channels")}</h2>
            {data.top_channels.length ? data.top_channels.map((row) => (
              <div key={row.channel} className="dash-channel-row">
                <span className="dash-channel-name">
                  <ChannelIcon channel={row.channel} /> {row.channel === "whatsapp_cloud" ? "WhatsApp API" : row.channel === "whatsapp" ? "WhatsApp" : row.channel}
                </span>
                <span className="dash-channel-bar" aria-hidden="true">
                  <i style={{ width: `${Math.round((row.conversations / topChannelMax) * 100)}%` }} />
                </span>
                <strong>{row.conversations.toLocaleString()}</strong>
              </div>
            )) : <p className="muted">{t("portal.dashboard.recent.empty")}</p>}
          </section>
        </div>
      </div>
    </div>
  );
}
