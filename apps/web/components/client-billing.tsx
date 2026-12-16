"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { Bot, CalendarClock, CreditCard, LoaderCircle, Wallet } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { Alert } from "@/components/ui";
import { PanelSkeleton } from "@/components/skeleton";
import { useToast } from "@/components/toast";
import { useLanguage, useT } from "@/lib/i18n";

type PrepaidTerm = {
  months: number;
  discount_percent: number;
  per_month_idr: Record<string, number>;
  total_idr: Record<string, number>;
};
type LedgerEntryView = {
  kind: string;
  amount_idr: number;
  tokens: number;
  reference: string;
  note: string;
  created_at: string;
};
type Balance = {
  client_id: string;
  billing_tier: string;
  wallet_balance_idr: number;
  ai_credit_balance_idr: number;
  ai_credit_expires_at: string | null;
  subscription_expires_at: string | null;
  prepaid_terms: PrepaidTerm[];
  trial_ends_at: string | null;
  trial_active: boolean;
  trial_days_left: number;
  pms_setup_paid_at: string | null;
  recent_entries: LedgerEntryView[];
};

const TIERS = ["essential", "complete"] as const;

function rupiah(value: number): string {
  return new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", maximumFractionDigits: 0 }).format(value);
}

function dateLabel(iso: string | null, locale: string): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString(locale, { day: "numeric", month: "short", year: "numeric" });
}

function capitalize(value: string): string {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : value;
}

export function ClientBilling({ clientId }: { clientId: string }) {
  const t = useT();
  const toast = useToast();
  const { lang } = useLanguage();
  const locale = lang === "es" ? "es-ES" : "en-GB";
  const [balance, setBalance] = useState<Balance | null>(null);
  const [error, setError] = useState("");
  const [tier, setTier] = useState<string>("complete");
  const [months, setMonths] = useState(1);
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const data = await api<Balance>(`/billing/clients/${clientId}/balance`);
    setBalance(data);
    setTier(data.billing_tier);
    const term = data.prepaid_terms.find((item) => item.months === 1) ?? data.prepaid_terms[0];
    if (term) setMonths(term.months);
  }, [clientId]);

  useEffect(() => {
    load().catch((err) => setError(messageFrom(err)));
  }, [load]);

  const terms = balance?.prepaid_terms ?? [];

  // Keep the amount at the term's price whenever the plan or term changes;
  // the admin can still lower it for a negotiated payment afterwards.
  useEffect(() => {
    const total = terms.find((item) => item.months === months)?.total_idr?.[tier];
    if (total != null) setAmount(String(total));
  }, [balance, tier, months]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const amountIdr = Number(amount);
    if (!Number.isFinite(amountIdr) || amountIdr < 0) return;
    setBusy(true);
    setError("");
    try {
      await api(`/billing/clients/${clientId}/manual-subscription`, {
        method: "POST",
        body: JSON.stringify({ tier, months, amount_idr: Math.round(amountIdr), note: note.trim() }),
      });
      toast.success(t("billing.adjust.success"));
      setNote("");
      await load();
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  if (!balance) {
    return error ? <Alert>{error}</Alert> : <><PanelSkeleton rows={2} /><PanelSkeleton rows={3} /></>;
  }

  const selectedTerm = terms.find((item) => item.months === months);

  return (
    <>
      {error && <Alert>{error}</Alert>}
      <section className="metrics-grid">
        <article className="metric-card">
          <span className="metric-icon blue"><CreditCard size={20} /></span>
          <div><small>{t("billing.clients.colPlan")}</small><strong>{capitalize(balance.billing_tier)}</strong><p>{balance.trial_active ? t("billing.adjust.trialEnds", { date: dateLabel(balance.trial_ends_at, locale), count: balance.trial_days_left }) : balance.subscription_expires_at ? t("billing.renewals.until", { date: dateLabel(balance.subscription_expires_at, locale) }) : "—"}</p></div>
        </article>
        <article className="metric-card">
          <span className="metric-icon green"><Bot size={20} /></span>
          <div><small>{t("billing.clients.colCredit")}</small><strong>{rupiah(balance.ai_credit_balance_idr)}</strong><p>{balance.ai_credit_expires_at ? t("billing.renewals.until", { date: dateLabel(balance.ai_credit_expires_at, locale) }) : "—"}</p></div>
        </article>
        <article className="metric-card">
          <span className="metric-icon violet"><Wallet size={20} /></span>
          <div><small>{t("billing.clients.colWallet")}</small><strong>{rupiah(balance.wallet_balance_idr)}</strong><p>{balance.pms_setup_paid_at ? dateLabel(balance.pms_setup_paid_at, locale) : "—"}</p></div>
        </article>
        <article className="metric-card">
          <span className="metric-icon amber"><CalendarClock size={20} /></span>
          <div><small>{t("billing.clients.colUntil")}</small><strong>{dateLabel(balance.subscription_expires_at, locale)}</strong><p>{balance.trial_active ? t("billing.adjust.trialEnds", { date: dateLabel(balance.trial_ends_at, locale), count: balance.trial_days_left }) : "—"}</p></div>
        </article>
      </section>

      <form className="page-form" onSubmit={submit}>
        <section className="form-section">
          <div className="section-copy"><h2>{t("billing.adjust.title")}</h2><p>{t("billing.adjust.subtitle")}</p></div>
          <div className="form-fields">
            <label>{t("billing.adjust.plan")}
              <select value={tier} onChange={(e) => setTier(e.target.value)}>
                {TIERS.map((name) => (
                  <option key={name} value={name}>{capitalize(name)}{selectedTerm ? ` (${rupiah(selectedTerm.per_month_idr[name] ?? 0)})` : ""}</option>
                ))}
              </select>
            </label>
            <label>{t("billing.adjust.term")}
              <select value={months} onChange={(e) => setMonths(Number(e.target.value))}>
                {(terms.length ? terms : [{ months: 1, discount_percent: 0 }]).map((term) => (
                  <option key={term.months} value={term.months}>{t("billing.range.months", { count: term.months })}{term.discount_percent > 0 ? ` (−${term.discount_percent}%)` : ""}</option>
                ))}
              </select>
            </label>
            <label>{t("billing.adjust.amount")}
              <input type="number" min="0" step="1000" inputMode="numeric" required value={amount} onChange={(e) => setAmount(e.target.value)} />
              <span className="field-help">{t("billing.adjust.amountHint")}</span>
            </label>
            <label>{t("billing.adjust.note")}
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("billing.adjust.notePlaceholder")} />
            </label>
          </div>
        </section>
        <div className="form-footer">
          <button className="button primary" disabled={busy}>{busy ? <LoaderCircle className="spin" size={17} /> : <CreditCard size={17} />} {t("billing.adjust.submit")}</button>
        </div>
      </form>

      <section className="panel">
        <div className="panel-head"><div><h3>{t("billing.adjust.history")}</h3></div></div>
        {balance.recent_entries.length ? (
          <div className="table-shell">
            <table className="data-table">
              <thead><tr><th>{t("billing.adjust.colMovement")}</th><th style={{ textAlign: "right" }}>{t("billing.adjust.colAmount")}</th><th>{t("billing.adjust.colDate")}</th></tr></thead>
              <tbody>
                {balance.recent_entries.map((entry, index) => (
                  <tr key={`${entry.reference}-${entry.created_at}-${index}`}>
                    <td>{entry.note || entry.kind}</td>
                    <td style={{ textAlign: "right" }}>{rupiah(entry.amount_idr)}</td>
                    <td>{dateLabel(entry.created_at, locale)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="inline-empty"><Wallet size={24} /><div><strong>{t("billing.adjust.historyEmpty")}</strong></div></div>
        )}
      </section>
    </>
  );
}
