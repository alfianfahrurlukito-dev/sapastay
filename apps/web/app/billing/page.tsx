"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowRight, Bot, CreditCard, TrendingUp, Wallet } from "lucide-react";
import { api } from "@/lib/api";
import { Alert, PageHead } from "@/components/ui";
import { PanelSkeleton } from "@/components/skeleton";
import { useLanguage, useT, type I18nKey } from "@/lib/i18n";

// Shape of GET /api/billing/overview (see apps/api/app/routers/billing.py).
type OverviewClient = {
  id: string;
  name: string;
  status: string;
  billing_tier: string;
  trial_ends_at: string | null;
  trial_days_left: number;
  subscription_expires_at: string | null;
  wallet_balance_idr: number;
  ai_credit_balance_idr: number;
  ai_credit_expires_at: string | null;
  pms_setup_paid_at: string | null;
};
type OverviewInvoice = {
  id: string;
  client_id: string;
  client_name: string;
  kind: string;
  tier: string;
  months: number;
  amount_idr: number;
  status: string;
  created_at: string;
  paid_at: string | null;
};
type MonthlyPoint = { month: string; amount_idr: number };
type BillingOverview = {
  billing_configured: boolean;
  today: string;
  clients_total: number;
  counts: Record<string, number>;
  trial_ending_soon: number;
  revenue: {
    paid_total_idr: number;
    pending_total_idr: number;
    paid_count: number;
    pending_count: number;
    by_kind_paid: Record<string, number>;
    by_kind_pending: Record<string, number>;
    by_tier_paid: Record<string, number>;
    monthly: MonthlyPoint[];
  };
  plans: {
    essential: { price_idr: number; credit_idr: number };
    complete: { price_idr: number; credit_idr: number };
    prepaid_terms: { months: number; discount_percent: number; per_month_idr: Record<string, number> }[];
  };
  renewals_due: { client_id: string; client_name: string; billing_tier: string; subscription_expires_at: string }[];
  clients: OverviewClient[];
  recent_invoices: OverviewInvoice[];
};

const RANGE_MONTHS = [3, 6, 12] as const;

// The billing states the overview returns, in the order the chips read.
const STATUS_ORDER = ["trial", "subscribed", "credit", "paused", "hand_billed", "expired"] as const;

function rupiah(value: number): string {
  return new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", maximumFractionDigits: 0 }).format(value);
}

function monthLabel(iso: string): string {
  const [year, month] = iso.split("-").map(Number);
  return new Date(year, month - 1, 1).toLocaleDateString("en-GB", { month: "short", year: "numeric" });
}

function dateLabel(iso: string | null, locale: string): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" });
}

function kindKey(kind: string): I18nKey {
  const map: Record<string, I18nKey> = {
    topup: "billing.revenue.kindTopup",
    subscription: "billing.revenue.kindSubscription",
    pms_setup: "billing.revenue.kindPmsSetup",
  };
  return map[kind] ?? "billing.revenue.kindTopup";
}

function StatusPill({ status, t }: { status: string; t: ReturnType<typeof useT> }) {
  const variants: Record<string, string> = {
    trial: "pill purple",
    subscribed: "pill green",
    paused: "pill red",
    expired: "pill red",
  };
  // The API reports snake_case statuses; the dicts key them in camelCase
  // (hand_billed -> handBilled), and lookup throws on a missing key. Keyed by
  // the STATUS_ORDER union so a new status without a dict entry fails the
  // type-check instead of crashing the page at runtime.
  const keyByStatus: Record<(typeof STATUS_ORDER)[number], I18nKey> = {
    trial: "billing.status.trial",
    subscribed: "billing.status.subscribed",
    credit: "billing.status.credit",
    paused: "billing.status.paused",
    hand_billed: "billing.status.handBilled",
    expired: "billing.status.expired",
  };
  const key = status in keyByStatus ? keyByStatus[status as (typeof STATUS_ORDER)[number]] : "billing.status.credit";
  return <span className={variants[status] ?? "pill"}>{t(key)}</span>;
}

export default function BillingPage() {
  const t = useT();
  const { lang } = useLanguage();
  const locale = lang === "es" ? "es-ES" : "en-GB";
  const [rangeMonths, setRangeMonths] = useState<number>(6);
  const [data, setData] = useState<BillingOverview | null>(null);
  const [error, setError] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");

  const load = useCallback(() => api<BillingOverview>(`/billing/overview?days=${rangeMonths * 30}`), [rangeMonths]);
  useEffect(() => {
    setError("");
    load()
      .then(setData)
      .catch((err) => setError(String(err?.message ?? err)));
  }, [load]);

  if (!data) {
    return (
      <div className="page">
        <PageHead eyebrow={t("billing.head.eyebrow")} title={t("billing.head.title")} description={t("billing.head.description")} />
        {error ? <Alert>{error}</Alert> : <><PanelSkeleton rows={3} /><PanelSkeleton rows={4} /></>}
      </div>
    );
  }

  const filteredClients = statusFilter === "all" ? data.clients : data.clients.filter((c) => c.status === statusFilter);
  const monthlyMax = Math.max(1, ...data.revenue.monthly.map((m) => m.amount_idr));
  const tierMax = Math.max(1, ...Object.values(data.revenue.by_tier_paid));

  return (
    <div className="page">
      <PageHead
        eyebrow={t("billing.head.eyebrow")}
        title={t("billing.head.title")}
        description={t("billing.head.description")}
        action={
          <label className="range-select">
            <select value={rangeMonths} onChange={(e) => setRangeMonths(Number(e.target.value))}>
              {RANGE_MONTHS.map((n) => <option key={n} value={n}>{t("billing.range.months", { count: n })}</option>)}
            </select>
          </label>
        }
      />

      {!data.billing_configured && <Alert>{t("billing.notConfigured")}</Alert>}

      <section className="metrics-grid">
        <article className="metric-card">
          <span className="metric-icon green"><Wallet size={20} /></span>
          <div><small>{t("billing.metrics.collected")}</small><strong>{rupiah(data.revenue.paid_total_idr)}</strong><p>{t("billing.metrics.collectedCaption")}</p></div>
        </article>
        <article className="metric-card">
          <span className="metric-icon amber"><CreditCard size={20} /></span>
          <div><small>{t("billing.metrics.pending")}</small><strong>{rupiah(data.revenue.pending_total_idr)}</strong><p>{t("billing.metrics.pendingCaption", { count: data.revenue.pending_count })}</p></div>
        </article>
        <article className="metric-card">
          <span className="metric-icon blue"><TrendingUp size={20} /></span>
          <div><small>{t("billing.metrics.subscribed")}</small><strong>{data.counts.subscribed ?? 0}</strong><p>{t("billing.metrics.subscribedCaption")}</p></div>
        </article>
        <article className="metric-card">
          <span className="metric-icon violet"><Bot size={20} /></span>
          <div><small>{t("billing.status.trial")}</small><strong>{data.trial_ending_soon}</strong><p>{t("billing.metrics.trialCaption", { count: data.trial_ending_soon })}</p></div>
        </article>
      </section>

      <section className="panel">
        <div className="panel-head"><div><h3>{t("billing.status.heading")}</h3></div></div>
        <div className="chip-row">
          {STATUS_ORDER.map((status) => (
            <button
              key={status}
              type="button"
              className={statusFilter === status ? "chip active" : "chip"}
              onClick={() => setStatusFilter(statusFilter === status ? "all" : status)}
            >
              <StatusPill status={status} t={t} />
              <strong>{data.counts[status] ?? 0}</strong>
            </button>
          ))}
        </div>
      </section>

      <section className="dashboard-row">
        <div className="panel trend-panel">
          <div className="panel-head"><div><h3>{t("billing.revenue.monthly")}</h3><p>{t("billing.revenue.subtitle")}</p></div></div>
          {data.revenue.monthly.some((m) => m.amount_idr > 0) ? (
            <>
              <div className="trend-chart">
                {data.revenue.monthly.map((m) => (
                  <div key={m.month} className="trend-col" title={`${monthLabel(m.month)}: ${rupiah(m.amount_idr)}`}>
                    <div className="trend-bar" style={{ height: `${Math.round((m.amount_idr / monthlyMax) * 100)}%` }} />
                  </div>
                ))}
              </div>
              <div className="trend-legend">
                <span>{monthLabel(data.revenue.monthly[0].month)}</span>
                <span>{monthLabel(data.revenue.monthly[data.revenue.monthly.length - 1].month)}</span>
              </div>
            </>
          ) : (
            <div className="inline-empty slim"><TrendingUp size={22} /><div><strong>{t("billing.revenue.monthlyEmpty")}</strong></div></div>
          )}
        </div>
        <div className="panel">
          <div className="panel-head"><div><h3>{t("billing.renewals.title")}</h3><p>{t("billing.renewals.subtitle")}</p></div></div>
          {data.renewals_due.length ? (
            <div className="rank-list">
              {data.renewals_due.map((r) => (
                <Link key={r.client_id} href={`/clients/${r.client_id}`} className="rank-row">
                  <span className="agent-avatar">{r.client_name.slice(0, 2).toUpperCase()}</span>
                  <strong>{r.client_name}</strong>
                  <span className="rank-count">{t("billing.renewals.until", { date: dateLabel(r.subscription_expires_at, locale) })}</span>
                </Link>
              ))}
            </div>
          ) : (
            <div className="inline-empty slim"><Bot size={22} /><div><strong>{t("billing.renewals.empty")}</strong></div></div>
          )}
        </div>
      </section>

      <section className="dashboard-row">
        <div className="panel">
          <div className="panel-head"><div><h3>{t("billing.revenue.paidTotal")}</h3><p>{t("billing.revenue.byKind")}</p></div></div>
          {Object.keys(data.revenue.by_kind_paid).length ? (
            <div className="usage-list">
              {Object.entries(data.revenue.by_kind_paid).map(([kind, amount]) => {
                const total = Math.max(1, ...Object.values(data.revenue.by_kind_paid));
                return (
                  <div className="usage-row" key={kind}>
                    <strong>{t(kindKey(kind))}</strong>
                    <div className="usage-track"><div className="usage-fill" style={{ width: `${Math.round((amount / total) * 100)}%` }} /></div>
                    <span className="usage-count">{rupiah(amount)}</span>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="inline-empty slim"><Wallet size={22} /><div><strong>{t("billing.revenue.byKindEmpty")}</strong></div></div>
          )}
        </div>
        <div className="panel">
          <div className="panel-head"><div><h3>{t("billing.revenue.byTier")}</h3><p>{t("billing.metrics.subscribedCaption")}</p></div></div>
          {Object.keys(data.revenue.by_tier_paid).length ? (
            <div className="usage-list">
              {Object.entries(data.revenue.by_tier_paid).map(([tier, amount]) => (
                <div className="usage-row" key={tier}>
                  <strong>{tier.charAt(0).toUpperCase() + tier.slice(1)}</strong>
                  <div className="usage-track"><div className="usage-fill" style={{ width: `${Math.round((amount / tierMax) * 100)}%` }} /></div>
                  <span className="usage-count">{rupiah(amount)}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="inline-empty slim"><CreditCard size={22} /><div><strong>{t("billing.revenue.byKindEmpty")}</strong></div></div>
          )}
        </div>
      </section>

      <section className="panel">
        <div className="panel-head"><div><h3>{t("billing.clients.title")}</h3><p>{t("billing.clients.subtitle")}</p></div>
          <label className="filter-select">
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="all">{t("billing.clients.filterAll")}</option>
              {STATUS_ORDER.map((status) => <option key={status} value={status}><StatusPill status={status} t={t} /></option>)}
            </select>
          </label>
        </div>
        {filteredClients.length ? (
          <div className="table-shell">
            <table className="data-table">
              <thead>
                <tr>
                  <th>{t("billing.clients.colClient")}</th>
                  <th>{t("billing.clients.colStatus")}</th>
                  <th>{t("billing.clients.colPlan")}</th>
                  <th>{t("billing.clients.colUntil")}</th>
                  <th>{t("billing.clients.colWallet")}</th>
                  <th>{t("billing.clients.colCredit")}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {filteredClients.map((client) => (
                  <tr key={client.id}>
                    <td>
                      <Link href={`/clients/${client.id}`} className="entity-cell">
                        <span className="entity-avatar">{client.name.slice(0, 2).toUpperCase()}</span>
                        <span><strong>{client.name}</strong></span>
                      </Link>
                    </td>
                    <td><StatusPill status={client.status} t={t} /></td>
                    <td>{client.billing_tier ? client.billing_tier.charAt(0).toUpperCase() + client.billing_tier.slice(1) : t("billing.clients.planNone")}</td>
                    <td>{dateLabel(client.subscription_expires_at, locale)}</td>
                    <td>{rupiah(client.wallet_balance_idr)}</td>
                    <td>{rupiah(client.ai_credit_balance_idr)}</td>
                    <td><Link href={`/clients/${client.id}`} className="row-arrow" aria-label={client.name}><ArrowRight size={17} /></Link></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="inline-empty"><Bot size={24} /><div><strong>{t("billing.clients.noMatches")}</strong></div></div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head"><div><h3>{t("billing.invoices.title")}</h3><p>{t("billing.invoices.subtitle")}</p></div></div>
        {data.recent_invoices.length ? (
          <div className="table-shell">
            <table className="data-table">
              <thead>
                <tr>
                  <th>{t("billing.invoices.colClient")}</th>
                  <th>{t("billing.invoices.colKind")}</th>
                  <th style={{ textAlign: "right" }}>{t("billing.invoices.colAmount")}</th>
                  <th>{t("billing.invoices.colStatus")}</th>
                  <th>{t("billing.invoices.colDate")}</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_invoices.map((invoice) => (
                  <tr key={invoice.id}>
                    <td><Link href={`/clients/${invoice.client_id}`}>{invoice.client_name}</Link></td>
                    <td>{invoice.kind === "subscription"
                      ? `${t("billing.revenue.kindSubscription")}${invoice.tier ? ` · ${invoice.tier.charAt(0).toUpperCase() + invoice.tier.slice(1)}` : ""}`
                      : t(kindKey(invoice.kind))}{invoice.kind === "subscription" && invoice.months > 1 ? ` · ${t("billing.invoices.monthsBadge", { count: invoice.months })}` : ""}</td>
                    <td style={{ textAlign: "right" }}>{rupiah(invoice.amount_idr)}</td>
                    <td><span className={invoice.status === "paid" ? "pill green" : "pill amber"}>{invoice.status === "paid" ? t("billing.invoices.statusPaid") : t("billing.invoices.statusPending")}</span></td>
                    <td>{dateLabel(invoice.created_at, locale)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="inline-empty"><CreditCard size={24} /><div><strong>{t("billing.invoices.empty")}</strong></div></div>
        )}
      </section>
    </div>
  );
}
