"use client";

import { useCallback, useEffect, useState } from "react";
import { Coins, LoaderCircle, TrendingDown, Wallet } from "lucide-react";
import { Alert } from "@/components/ui";
import { api, messageFrom } from "@/lib/api";
import { useLanguage, useT } from "@/lib/i18n";

type UsageDay = { date: string; amount_idr: number; tokens: number };
type UsageEntry = { amount_idr: number; tokens: number; created_at: string };
type AiUsage = {
  ai_credit_balance_idr: number;
  ai_credit_expires_at: string | null;
  wallet_balance_idr: number;
  total_balance_idr: number;
  spent_total_idr: number;
  tokens_total: number;
  spent_30d_idr: number;
  tokens_30d: number;
  ai_paused: boolean;
  ai_pause_reason: string;
  daily: UsageDay[];
  recent: UsageEntry[];
};

function rupiah(value: number): string {
  const fraction = Number.isInteger(value) ? 0 : 2;
  return new Intl.NumberFormat("id-ID", {
    style: "currency", currency: "IDR", minimumFractionDigits: fraction, maximumFractionDigits: fraction,
  }).format(value);
}

function shortDate(iso: string, locale: string): string {
  const date = new Date(`${iso}T00:00:00`);
  return date.toLocaleDateString(locale, { day: "numeric", month: "short" });
}

/** The portal's AI token monitoring: the balance left to spend, what the
 * agents have used, a 30-day spend chart and the latest debits. Read-only;
 * the money itself is topped up in the Billing tab. */
export function AiUsageView({ slug, onOpenBilling }: { slug: string; onOpenBilling: () => void }) {
  const t = useT();
  const { lang } = useLanguage();
  const locale = lang === "es" ? "es" : "en";
  const [data, setData] = useState<AiUsage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    const tz = new Date().getTimezoneOffset();
    return api<AiUsage>(`/portal/${slug}/ai-usage?tz_offset=${tz}`);
  }, [slug]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    load()
      .then((info) => { if (!cancelled) setData(info); })
      .catch((err) => { if (!cancelled) setError(messageFrom(err)); })
      .finally(() => { if (!cancelled) setLoading(false); });
    const id = setInterval(() => {
      load().then((info) => { if (!cancelled) setData(info); }).catch(() => {});
    }, 30000);
    return () => { cancelled = true; clearInterval(id); };
  }, [load]);

  if (loading) return <div className="portal-loader"><LoaderCircle className="spin" /> {t("portal.loader.loading")}</div>;
  if (!data) return error ? <Alert>{error}</Alert> : null;

  const dateLabel = (iso: string | null) =>
    iso ? new Date(iso).toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" }) : "—";
  const dayMax = Math.max(1, ...data.daily.map((day) => day.amount_idr));
  const hasSpend30d = data.spent_30d_idr > 0;

  return (
    <div className="portal-ai-usage">
      {error && <Alert>{error}</Alert>}
      {data.ai_paused && (
        <Alert>
          <strong>{t("portal.billing.aiPausedTitle")}</strong>{" "}
          {data.ai_pause_reason === "trial_ended"
            ? t("portal.billing.aiPausedTrial")
            : data.ai_pause_reason === "subscription_ended"
            ? t("portal.billing.aiPausedSubscription")
            : t("portal.billing.aiPausedCredit")}
        </Alert>
      )}

      <div className="ai-usage-kpis">
        <article className="ai-usage-kpi">
          <span className="kpi-label"><Coins size={15} /> {t("portal.aiUsage.remaining")}</span>
          <strong className="ai-usage-amount">{rupiah(data.total_balance_idr)}</strong>
          <small>
            {t("portal.aiUsage.creditLine", { credit: rupiah(data.ai_credit_balance_idr) })}
            {" · "}
            {t("portal.aiUsage.walletLine", { wallet: rupiah(data.wallet_balance_idr) })}
          </small>
          {data.ai_credit_expires_at && (
            <small>{t("portal.aiUsage.creditExpires", { date: dateLabel(data.ai_credit_expires_at) })}</small>
          )}
        </article>
        <article className="ai-usage-kpi">
          <span className="kpi-label"><TrendingDown size={15} /> {t("portal.aiUsage.spentTotal")}</span>
          <strong className="ai-usage-amount">{rupiah(data.spent_total_idr)}</strong>
          <small>{t("portal.aiUsage.tokensTotal", { tokens: data.tokens_total.toLocaleString(locale) })}</small>
        </article>
        <article className="ai-usage-kpi">
          <span className="kpi-label"><Wallet size={15} /> {t("portal.aiUsage.spent30d")}</span>
          <strong className="ai-usage-amount">{rupiah(data.spent_30d_idr)}</strong>
          <small>{t("portal.aiUsage.tokens30d", { tokens: data.tokens_30d.toLocaleString(locale) })}</small>
        </article>
      </div>

      <section className="ai-usage-panel">
        <header>
          <h3>{t("portal.aiUsage.chartTitle")}</h3>
          <button type="button" className="button" onClick={onOpenBilling}>{t("portal.aiUsage.topUp")}</button>
        </header>
        {hasSpend30d ? (
          <>
            <div className="ai-usage-chart" role="img" aria-label={t("portal.aiUsage.chartTitle")}>
              {data.daily.map((day, index) => (
                <div className="ai-usage-bar" key={day.date}>
                  <i style={{ height: `${Math.max(2, Math.round((day.amount_idr / dayMax) * 100))}%` }} />
                  <span>
                    {shortDate(day.date, locale)} · {rupiah(day.amount_idr)} · {t("portal.aiUsage.tokensShort", { tokens: day.tokens.toLocaleString(locale) })}
                  </span>
                  {index === data.daily.length - 1 && <em className="ai-usage-today">{t("portal.aiUsage.today")}</em>}
                </div>
              ))}
            </div>
            <div className="ai-usage-axis">
              <span>{shortDate(data.daily[0].date, locale)}</span>
              <span>{shortDate(data.daily[data.daily.length - 1].date, locale)}</span>
            </div>
          </>
        ) : (
          <p className="muted">{t("portal.aiUsage.chartEmpty")}</p>
        )}
      </section>

      <section className="ai-usage-panel">
        <header>
          <h3>{t("portal.aiUsage.recentTitle")}</h3>
        </header>
        {data.recent.length ? (
          <div className="table-shell">
            <table className="data-table ai-usage-table">
              <thead>
                <tr>
                  <th>{t("portal.aiUsage.colDate")}</th>
                  <th>{t("portal.aiUsage.colTokens")}</th>
                  <th>{t("portal.aiUsage.colAmount")}</th>
                </tr>
              </thead>
              <tbody>
                {data.recent.map((entry, index) => (
                  <tr key={`${entry.created_at}-${index}`}>
                    <td>{new Date(entry.created_at).toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
                    <td>{entry.tokens.toLocaleString(locale)}</td>
                    <td>{rupiah(entry.amount_idr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted">{t("portal.aiUsage.recentEmpty")}</p>
        )}
      </section>
    </div>
  );
}
