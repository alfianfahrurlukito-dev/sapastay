"use client";

import { FormEvent, useState } from "react";
import { Building2, LoaderCircle, ShieldCheck } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { Alert } from "@/components/ui";
import { PasswordInput } from "@/components/password-input";

// Public hotel sign-up: creates the hotel's client workspace and portal
// admin, then continues straight to the portal Billing tab so the owner
// can subscribe or top up without anyone on the agency side intervening.
export default function HotelSignupPage() {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    const data = Object.fromEntries(new FormData(event.currentTarget));
    try {
      const res = await api<{ billing_path: string }>("/signup/hotel", {
        method: "POST",
        body: JSON.stringify({
          business_name: data.business_name,
          name: data.name,
          email: data.email,
          password: data.password,
        }),
      });
      window.location.assign(res.billing_path);
    } catch (err) {
      setError(messageFrom(err));
      setBusy(false);
    }
  }

  return (
    <main className="access-page agency-access">
      <header className="access-topbar">
        <div className="access-brand"><span className="openlivery-icon"><img src="/brand/sapastay-mark.svg" alt="" /></span><strong>SapaStay</strong></div>
      </header>
      <div className="access-layout">
        <section className="access-intro">
          <span className="access-eyebrow">{t("hotelSignup.eyebrow")}</span>
          <h1>{t("hotelSignup.title")}</h1>
          <p>{t("hotelSignup.description")}</p>
          <img className="access-hero-image" src="/brand/villa-beach.jpg" alt="" />
        </section>
        <section className="access-form-wrap">
          <div className="access-card">
            <span className="access-card-label"><Building2 size={15} /> {t("hotelSignup.cardLabel")}</span>
            <h2>{t("hotelSignup.cardTitle")}</h2>
            <p>{t("hotelSignup.cardSubtitle")}</p>
            <form onSubmit={submit} className="access-form">
              <label>{t("hotelSignup.businessName")}<input name="business_name" required minLength={2} placeholder={t("hotelSignup.businessNamePlaceholder")} /></label>
              <label>{t("auth.yourName")}<input name="name" minLength={2} placeholder={t("auth.yourNamePlaceholder")} /></label>
              <label>{t("auth.email")}<input name="email" required type="email" placeholder={t("auth.emailPlaceholder")} /></label>
              <label>{t("auth.password")}<PasswordInput name="password" required minLength={8} placeholder={t("auth.passwordPlaceholder")} /></label>
              {error && <Alert>{error}</Alert>}
              <button className="button primary full" disabled={busy}>{busy && <LoaderCircle className="spin" size={17} />}{t("hotelSignup.submit")}</button>
            </form>
            <p className="access-security"><ShieldCheck size={14} /> {t("auth.securityNote")}</p>
          </div>
        </section>
      </div>
    </main>
  );
}
