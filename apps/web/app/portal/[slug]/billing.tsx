"use client";

import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, LoaderCircle, Wallet } from "lucide-react";
import { Alert } from "@/components/ui";
import { api, messageFrom } from "@/lib/api";
import { useLanguage, useT } from "@/lib/i18n";

type PlanInfo = { price_idr: number; credit_idr: number; months: number };
type BillingEntry = { kind: string; amount_idr: number; tokens: number; note: string; created_at: string };
type BillingSummary = {
  billing_configured: boolean;
  billing_tier: string;
  wallet_balance_idr: number;
  ai_credit_balance_idr: number;
  ai_credit_expires_at: string | null;
  subscription_expires_at: string | null;
  trial_ends_at: string | null;
  trial_active: boolean;
  trial_days_left: number;
  ai_paused: boolean;
  ai_pause_reason: string;
  pms_setup_paid_at: string | null;
  plans: {
    essential: PlanInfo;
    complete: PlanInfo;
    pms_setup: { price_idr: number; paid: boolean };
    topup_min_idr: number;
  };
  recent_entries: BillingEntry[];
};

const PRESETS = [50_000, 100_000, 299_000, 500_000];

function rupiah(value: number): string {
  return new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", maximumFractionDigits: 0 }).format(value);
}

/** The portal's Billing tab (admins only, gated by the billing.manage
 * permission): the free trial, balances, subscription plans, wallet
 * top-ups, and the PMS setup fee, all paid through Poketo. Nothing is
 * credited here — only the signed Poketo webhook credits the balances. */
export function BillingView({ slug }: { slug: string }) {
  const t = useT();
  const { lang } = useLanguage();
  const locale = lang === "es" ? "es" : "en";
  const [data, setData] = useState<BillingSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [amount, setAmount] = useState("100000");

  const load = useCallback(() => api<BillingSummary>(`/portal/${slug}/billing`), [slug]);
  useEffect(() => {
    setLoading(true); setError("");
    load().then(setData).catch((err) => setError(messageFrom(err))).finally(() => setLoading(false));
  }, [load]);

  const dateLabel = (iso: string | null) =>
    iso ? new Date(iso).toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" }) : "—";
  const kindLabel = (kind: string) =>
    kind === "topup" ? t("portal.billing.kindTopup")
    : kind === "subscription" ? t("portal.billing.kindSubscription")
    : kind === "pms_setup" ? t("portal.billing.kindPmsSetup")
    : kind === "trial" ? t("portal.billing.kindTrial")
    : kind === "ai_debit" ? t("portal.billing.kindAiDebit")
    : t("portal.billing.kindOther");

  async function pay(payload: { kind: string; tier?: string; amount_idr?: number }, key: string) {
    setBusy(key); setError("");
    try {
      const res = await api<{ payment_url: string | null }>(`/portal/${slug}/billing/invoices`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (!res.payment_url) throw new Error(t("portal.billing.noPaymentLink"));
      window.location.assign(res.payment_url);
    } catch (err) {
      setError(messageFrom(err));
      setBusy("");
    }
  }

  if (loading) return <div className="portal-loader"><LoaderCircle className="spin" /> {t("portal.loader.loading")}</div>;
  if (!data) return error ? <Alert>{error}</Alert> : null;

  const amountValue = Number(amount.replace(/[^\d]/g, ""));
  const topupValid = Number.isFinite(amountValue) && amountValue >= data.plans.topup_min_idr;
  const planCard = (key: "essential" | "complete") => {
    const plan = data.plans[key];
    const isCurrent = data.billing_tier === key && data.subscription_expires_at !== null;
    return (
      <div className="report-card" key={key}>
        <h3>{key === "essential" ? t("portal.billing.essential") : t("portal.billing.complete")}</h3>
        <p><strong>{rupiah(plan.price_idr)}</strong></p>
        <p>{plan.months === 1
          ? t("portal.billing.planIncludes", { credit: rupiah(plan.credit_idr).replace(/^Rp\s?/, "") })
          : t("portal.billing.planIncludesMany", { credit: rupiah(plan.credit_idr).replace(/^Rp\s?/, ""), months: String(plan.months) })}</p>
        <button type="button" className="button primary" disabled={!data.billing_configured || busy !== ""}
          onClick={() => pay({ kind: "subscription", tier: key }, key)}>
          {busy === key ? <LoaderCircle className="spin" size={15} /> : null}
          {isCurrent ? t("portal.billing.renew") : t("portal.billing.subscribe")}
        </button>
      </div>
    );
  };

  return (
    <div className="portal-settings">
      <section className="form-section">
        <div className="section-copy">
          <h2>{t("portal.billing.title")}</h2>
          <p>{t("portal.billing.copy")}</p>
        </div>
        <div className="form-fields">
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
          {data.trial_ends_at && (
            <div className={`trial-banner${data.trial_active ? "" : " ended"}`}>
              <strong>
                {data.trial_active
                  ? t("portal.billing.trialActive", { days: String(data.trial_days_left) })
                  : t("portal.billing.trialEnded")}
              </strong>
              <small>
                {data.trial_active
                  ? t("portal.billing.trialCopy", { date: dateLabel(data.trial_ends_at) })
                  : t("portal.billing.trialEndedCopy")}
              </small>
            </div>
          )}
          {!data.billing_configured && <Alert>{t("portal.billing.notConfigured")}</Alert>}
          <p><strong>{t("portal.billing.currentPlan")}:</strong> {data.billing_tier === "essential" ? t("portal.billing.essential") : t("portal.billing.complete")}
            {data.subscription_expires_at ? ` · ${t("portal.billing.subscriptionUntil", { date: dateLabel(data.subscription_expires_at) })}` : ` · ${t("portal.billing.noSubscription")}`}</p>
          <p><strong>{t("portal.billing.aiCredit")}:</strong> {rupiah(data.ai_credit_balance_idr)}
            {data.ai_credit_expires_at ? ` · ${t("portal.billing.aiCreditUntil", { date: dateLabel(data.ai_credit_expires_at) })}` : ""}</p>
          <p><strong>{t("portal.billing.wallet")}:</strong> {rupiah(data.wallet_balance_idr)}</p>
          <p className="muted">{t("portal.billing.walletCopy")}</p>
        </div>
      </section>

      <section className="form-section">
        <div className="section-copy">
          <h2>{t("portal.billing.plansTitle")}</h2>
        </div>
        <div className="form-fields">
          <div className="report-columns">
            {planCard("essential")}
            {planCard("complete")}
          </div>
        </div>
      </section>

      <section className="form-section">
        <div className="section-copy">
          <h2><Wallet size={16} /> {t("portal.billing.topupTitle")}</h2>
          <p>{t("portal.billing.topupCopy")}</p>
        </div>
        <div className="form-fields">
          <div className="report-selects">
            {PRESETS.map((preset) => (
              <button type="button" key={preset} className={amountValue === preset ? "button primary" : "button"}
                onClick={() => setAmount(String(preset))}>
                {rupiah(preset)}
              </button>
            ))}
          </div>
          <label>{t("portal.billing.amountLabel")}
            <input type="text" inputMode="numeric" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="100000" />
          </label>
          <p className="muted">{t("portal.billing.topupMin", { min: rupiah(data.plans.topup_min_idr).replace(/^Rp\s?/, "") })}</p>
          <button type="button" className="button primary" disabled={!data.billing_configured || !topupValid || busy !== ""}
            onClick={() => pay({ kind: "topup", amount_idr: amountValue }, "topup")}>
            {busy === "topup" ? <LoaderCircle className="spin" size={15} /> : null}
            {busy === "topup" ? t("portal.billing.redirecting") : t("portal.billing.payTopup")}
          </button>
        </div>
      </section>

      <section className="form-section">
        <div className="section-copy">
          <h2>{t("portal.billing.pmsTitle")}</h2>
          <p>{t("portal.billing.pmsCopy")}</p>
        </div>
        <div className="form-fields">
          {data.pms_setup_paid_at ? (
            <p><CheckCircle2 size={15} /> {t("portal.billing.pmsPaid", { date: dateLabel(data.pms_setup_paid_at) })}</p>
          ) : (
            <button type="button" className="button primary" disabled={!data.billing_configured || busy !== ""}
              onClick={() => pay({ kind: "pms_setup" }, "pms_setup")}>
              {busy === "pms_setup" ? <LoaderCircle className="spin" size={15} /> : null}
              {t("portal.billing.payPms")} · {rupiah(data.plans.pms_setup.price_idr)}
            </button>
          )}
        </div>
      </section>

      <section className="form-section">
        <div className="section-copy">
          <h2>{t("portal.billing.recentTitle")}</h2>
        </div>
        <div className="form-fields">
          {data.recent_entries.length ? data.recent_entries.map((entry, i) => (
            <p key={i}>
              <strong style={{ color: entry.amount_idr >= 0 ? "#0f8b76" : undefined }}>
                {entry.amount_idr >= 0 ? "+" : "-"}{rupiah(Math.abs(entry.amount_idr))}
              </strong>{" "}
              {kindLabel(entry.kind)} · {new Date(entry.created_at).toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}
              {entry.note ? <span className="muted"> · {entry.note}</span> : null}
            </p>
          )) : <p className="muted">{t("portal.billing.noTransactions")}</p>}
        </div>
      </section>
    </div>
  );
}
