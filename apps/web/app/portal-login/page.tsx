"use client";

import { FormEvent, useState } from "react";
import { DoorOpen, LoaderCircle, ShieldCheck } from "lucide-react";
import { api, messageFrom } from "@/lib/api";
import { useT } from "@/lib/i18n";
import { Alert } from "@/components/ui";

type FoundPortal = { portal_slug: string; client_name: string };

// Public portal finder linked from the landing page's Sign in button: the
// visitor enters the email they signed up with and is taken to their own
// hotel portal login (their subdomain when wildcard hosting is on, the
// path-based portal otherwise — both serve the same page).
export default function PortalLoginPage() {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [portals, setPortals] = useState<FoundPortal[]>([]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    setPortals([]);
    const email = String(new FormData(event.currentTarget).get("email") || "");
    try {
      const res = await api<{ portals: FoundPortal[] }>(
        `/signup/portal-by-email?email=${encodeURIComponent(email)}`,
      );
      if (!res.portals.length) {
        setError(t("hotelSignup.portalNotFound"));
      } else if (res.portals.length === 1) {
        window.location.assign(`/portal/${encodeURIComponent(res.portals[0].portal_slug)}`);
        return;
      } else {
        setPortals(res.portals);
      }
    } catch (err) {
      setError(messageFrom(err));
    } finally {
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
          <h1>{t("hotelSignup.loginTitle")}</h1>
          <p>{t("hotelSignup.loginSubtitle")}</p>
          <img className="access-hero-image" src="/brand/villa-beach.jpg" alt="" />
        </section>
        <section className="access-form-wrap">
          <div className="access-card">
            <span className="access-card-label"><DoorOpen size={15} /> {t("hotelSignup.loginCardLabel")}</span>
            <h2>{t("hotelSignup.loginTitle")}</h2>
            <p>{t("hotelSignup.loginSubtitle")}</p>
            <form onSubmit={submit} className="access-form">
              <label>{t("auth.email")}<input name="email" required type="email" placeholder={t("auth.emailPlaceholder")} /></label>
              {error && <Alert>{error}</Alert>}
              <button className="button primary full" disabled={busy}>{busy && <LoaderCircle className="spin" size={17} />}{t("hotelSignup.loginSubmit")}</button>
            </form>
            {portals.length > 1 && (
              <div className="access-form">
                <p>{t("hotelSignup.choosePortal")}</p>
                {portals.map((portal) => (
                  <button key={portal.portal_slug} type="button" className="button full"
                    onClick={() => window.location.assign(`/portal/${encodeURIComponent(portal.portal_slug)}`)}>
                    {portal.client_name}
                  </button>
                ))}
              </div>
            )}
            <p className="access-security"><ShieldCheck size={14} /> {t("auth.securityNote")}</p>
          </div>
        </section>
      </div>
    </main>
  );
}
