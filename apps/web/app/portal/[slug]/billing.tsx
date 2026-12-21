"use client";

import { useCallback, useEffect, useState } from "react";
import { LoaderCircle, Wallet } from "lucide-react";
import { Alert } from "@/components/ui";
import { api, messageFrom } from "@/lib/api";
import { useLanguage, useT } from "@/lib/i18n";

type BillingEntry = { kind: string; amount_idr: number; coins: number; tokens: number; note: string; created_at: string };
type BillingSummary = {
  billing_configured: boolean;
  wallet_balance_idr: number;
  wallet_coins: number;
  ai_credit_balance_idr: number;
  ai_credit_coins: number;
  ai_credit_expires_at: string | null;
  total_balance_idr: number;
  total_coins: number;
  trial_ends_at: string | null;
  trial_active: boolean;
  trial_days_left: number;
  ai_paused: boolean;
  ai_pause_reason: string;
  coins: {
    price_idr: number;
    per_pack: number;
    pack_price_idr: number;
    min_topup_idr: number;
    min_topup_coins: number;
  };
  recent_entries: BillingEntry[];
};

const PRESETS = [50_000, 100_000, 250_000, 500_000];

function rupiah(value: number): string {
  const fraction = Number.isInteger(value) ? 0 : 2;
  return new Intl.NumberFormat("id-ID", {
    style: "currency", currency: "IDR", minimumFractionDigits: fraction, maximumFractionDigits: fraction,
  }).format(value);
}

/** The portal's Billing tab (admins only, gated by the billing.manage
 * permission): the coin balances and coin top-ups, paid through Poketo.
 * Nothing is credited here: only the signed Poketo webhook adds coins. */
export function BillingView({ slug }: { slug: string }) {
  const t = useT();
  const { lang } = useLanguage();
  const locale = lang === "es" ? "es" : "en";
  const [data, setData] = useState<BillingSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [amount, setAmount] = useState("50000");

  const load = useCallback(() => api<BillingSummary>(`/portal/${slug}/billing`), [slug]);
  useEffect(() => {
    setLoading(true); setError("");
    load().then(setData).catch((err) => setError(messageFrom(err))).finally(() => setLoading(false));
  }, [load]);

  const dateLabel = (iso: string | null) =>
    iso ? new Date(iso).toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" }) : "—";
  const kindLabel = (kind: string) =>
    kind === "ai_debit" ? t("portal.billing.kindAiDebit")
    : kind === "topup" ? t("portal.billing.kindTopup")
    : t("portal.billing.kindAdjustment");

  async function pay(amountIdr: number, key: string) {
    setBusy(key); setError("");
    try {
      const res = await api<{ payment_url: string | null }>(`/portal/${slug}/billing/invoices`, {
        method: "POST",
        body: JSON.stringify({ kind: "topup", amount_idr: amountIdr }),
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
  const topupValid = Number.isFinite(amountValue) && amountValue >= data.coins.min_topup_idr;
  const coinsForAmount = topupValid ? Math.floor(amountValue / data.coins.price_idr) : 0;
  const coinText = (coins: number) => t("portal.billing.coinAmount", { coins: coins.toLocaleString(locale) });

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
          <p>
            <strong>{t("portal.billing.totalBalance")}:</strong> {coinText(data.total_coins)}{" "}
            <span className="muted">({rupiah(data.total_balance_idr)})</span>
          </p>
          <p>
            <strong>{t("portal.billing.aiCredit")}:</strong> {coinText(data.ai_credit_coins)}{" "}
            <span className="muted">({rupiah(data.ai_credit_balance_idr)})</span>
            {data.ai_credit_expires_at ? ` · ${t("portal.billing.aiCreditUntil", { date: dateLabel(data.ai_credit_expires_at) })}` : ""}
          </p>
          <p>
            <strong>{t("portal.billing.wallet")}:</strong> {coinText(data.wallet_coins)}{" "}
            <span className="muted">({rupiah(data.wallet_balance_idr)})</span>
          </p>
          <p className="muted">{t("portal.billing.walletCopy")}</p>
          <p className="muted">
            {t("portal.billing.coinRate", {
              price: rupiah(data.coins.price_idr).replace(/^Rp\s?/, ""),
              coins: data.coins.per_pack.toLocaleString(locale),
              pack: rupiah(data.coins.pack_price_idr).replace(/^Rp\s?/, ""),
            })}
          </p>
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
            <input type="text" inputMode="numeric" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="50000" />
          </label>
          {topupValid && <p className="muted">{t("portal.billing.coinsForAmount", { coins: coinsForAmount.toLocaleString(locale) })}</p>}
          <p className="muted">
            {t("portal.billing.topupMin", {
              min: rupiah(data.coins.min_topup_idr).replace(/^Rp\s?/, ""),
              coins: data.coins.min_topup_coins.toLocaleString(locale),
            })}
          </p>
          <button type="button" className="button primary" disabled={!data.billing_configured || !topupValid || busy !== ""}
            onClick={() => pay(amountValue, "topup")}>
            {busy === "topup" ? <LoaderCircle className="spin" size={15} /> : null}
            {busy === "topup" ? t("portal.billing.redirecting") : t("portal.billing.payTopup")}
          </button>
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
                {entry.amount_idr >= 0 ? "+" : "-"}{coinText(entry.coins)}
              </strong>{" "}
              {kindLabel(entry.kind)} · {new Date(entry.created_at).toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}
              <span className="muted"> · {rupiah(Math.abs(entry.amount_idr))}</span>
            </p>
          )) : <p className="muted">{t("portal.billing.noTransactions")}</p>}
        </div>
      </section>
    </div>
  );
}
