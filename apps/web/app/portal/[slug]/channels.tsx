"use client";

// The portal's Channels tab: the business connects its own messaging
// channels. The cards mirror the agency's channel grid, and the setup
// screens behind them are the same components — they call this portal's own
// routes through `portalChannelRequest`, which rewrites the agency paths
// they speak.

import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { Globe2, LoaderCircle, MessageCircle, QrCode } from "lucide-react";
import { Alert } from "@/components/ui";
import { WhatsAppCloudSetup } from "@/components/channels/whatsapp-cloud";
import { WhatsAppSetup } from "@/components/channels/whatsapp";
import { WebChatSetup } from "@/components/channels/webchat";
import { SocialChannelSetup } from "@/components/channels/social";
import { TelegramSetup } from "@/components/channels/telegram";
import { api, ApiError, messageFrom } from "@/lib/api";
import { accountName, ChannelIcon, ChannelStateBadge, manyState, portalChannelRequest, socialState, type ChannelStatus } from "@/lib/channels";
import { useT } from "@/lib/i18n";
import type { AgentSummary, Client, SocialChannel, TelegramChannel, WhatsAppChannel, WhatsAppCloudChannel, WidgetChannel } from "@/types";

/** The channel a setup screen is open on, kept in the address as
 * `?channel=<kind>` so a reload lands on it. */
type ChannelKind = "whatsapp-cloud" | "whatsapp" | "webchat" | "instagram" | "messenger" | "telegram";
const CHANNEL_KINDS: ChannelKind[] = ["whatsapp-cloud", "whatsapp", "webchat", "instagram", "messenger", "telegram"];
type CardKey = "whatsapp_cloud" | "whatsapp" | "webchat" | "instagram" | "messenger" | "telegram";

/** The open screen also rides in sessionStorage: a return from a provider's
 * authorization lands on this tab with no channel in the address, and has to
 * reopen the screen that started it. */
const storageKey = (slug: string) => `portal-channel:${slug}`;

function writeChannelQuery(kind: ChannelKind | null) {
  const url = new URL(window.location.href);
  if (kind) url.searchParams.set("channel", kind); else url.searchParams.delete("channel");
  window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
}

function readChannel(slug: string): ChannelKind | null {
  const asked = new URLSearchParams(window.location.search).get("channel");
  const remembered = asked || window.sessionStorage.getItem(storageKey(slug));
  return remembered && (CHANNEL_KINDS as string[]).includes(remembered) ? (remembered as ChannelKind) : null;
}

export function ChannelsView({ slug }: { slug: string }) {
  const t = useT();
  const request = useMemo(() => portalChannelRequest(slug), [slug]);
  const base = useMemo(() => `/portal/${slug}`, [slug]);
  const [client, setClient] = useState<Client | null>(null);
  const [active, setActive] = useState<ChannelKind | null>(null);
  const [cards, setCards] = useState<Record<CardKey, ChannelStatus> | null>(null);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);

  // The setup screens want the client as the agency knows it: id, name, agents.
  useEffect(() => {
    Promise.all([
      api<{ client_id: string; client_name: string }>(`${base}/me`),
      api<AgentSummary[]>(`${base}/agents`),
    ]).then(([me, agents]) => setClient({ id: me.client_id, name: me.client_name, agents } as Client))
      .catch((err) => setError(messageFrom(err)));
  }, [base]);

  // Land on the screen the address (or sessionStorage) names.
  useEffect(() => { setActive(readChannel(slug)); }, [slug]);

  // One card per kind, connected when any account of it is, named by them.
  useEffect(() => {
    const missing = (err: unknown) => { if (err instanceof ApiError && err.status === 404) return null; throw err; };
    Promise.all([
      api<WhatsAppCloudChannel[]>(`${base}/channels/whatsapp-cloud`),
      api<WhatsAppChannel[]>(`${base}/channels/whatsapp`),
      api<WidgetChannel>(`${base}/channels/webchat`).catch(missing),
      api<SocialChannel[]>(`${base}/channels/instagram`),
      api<SocialChannel[]>(`${base}/channels/messenger`),
      api<TelegramChannel[]>(`${base}/channels/telegram`),
    ]).then(([cloud, qr, widget, instagram, messenger, telegram]) => setCards({
      whatsapp_cloud: manyState(cloud, (item) => item.status === "connected" ? "connected" : "disconnected", (item) => item.phone_number || item.display_name || "", (item, n) => accountName(item, t("clients.whatsappCloud.numberFallback", { n })), t("clients.detail.channelNumbers", { count: cloud.length, connected: cloud.filter((item) => item.status === "connected").length })),
      whatsapp: manyState(qr, (item) => item.status === "connected" ? "connected" : item.status === "qr" || item.status === "connecting" || item.status === "reconnecting" ? "pending" : "disconnected", (item) => item.phone_number || "", (item, n) => accountName(item, t("clients.whatsapp.lineFallback", { n })), t("clients.detail.channelNumbers", { count: qr.length, connected: qr.filter((item) => item.status === "connected").length })),
      webchat: widget ? { state: widget.is_enabled ? "connected" : "disconnected" } : { state: "off" },
      instagram: manyState(instagram, (item) => socialState(item).state, (item) => socialState(item).detail || "", (item, n) => accountName(item, t("social.accountFallback", { n })), t("clients.detail.channelAccounts", { count: instagram.length, connected: instagram.filter((item) => socialState(item).state === "connected").length })),
      messenger: manyState(messenger, (item) => socialState(item).state, (item) => socialState(item).detail || "", (item, n) => accountName(item, t("social.accountFallback", { n })), t("clients.detail.channelAccounts", { count: messenger.length, connected: messenger.filter((item) => socialState(item).state === "connected").length })),
      telegram: manyState(telegram, (item) => socialState(item).state, (item) => socialState(item).detail || "", (item, n) => accountName(item, t("telegram.botFallback", { n })), t("clients.detail.channelAccounts", { count: telegram.length, connected: telegram.filter((item) => socialState(item).state === "connected").length })),
    })).catch((err) => setError(messageFrom(err)));
  }, [base, t, version]);

  const openChannel = (kind: ChannelKind) => {
    setActive(kind);
    window.sessionStorage.setItem(storageKey(slug), kind);
    writeChannelQuery(kind);
  };
  const closeChannel = () => {
    setActive(null);
    window.sessionStorage.removeItem(storageKey(slug));
    writeChannelQuery(null);
    // Back on the cards: a setup may have connected or removed accounts.
    setCards(null);
    setVersion((v) => v + 1);
  };

  if (!client) return <div className="page-loading"><LoaderCircle className="spin" /> {t("common.loading")}</div>;
  const state = (key: CardKey) => cards?.[key]?.state ?? "loading";
  const detail = (key: CardKey) => cards?.[key]?.detail ?? "";
  const card = (key: CardKey, title: string, icon: ReactNode, span: string, fallback: string, kind: ChannelKind, action = t("clients.detail.configure")) => (
    <article data-channel={kind} className={state(key) === "connected" ? "channel-live" : ""}>
      <span className={span}>{icon}</span>
      <div><strong>{title} <ChannelStateBadge state={state(key)} /></strong><small>{detail(key) || fallback}</small></div>
      <button type="button" className="button secondary" onClick={() => openChannel(kind)}>{action}</button>
    </article>
  );

  return <section className="form-section">
    <div className="section-copy">
      <h2>{t("portal.settings.channels.title")}</h2>
      <p>{t("portal.settings.channels.copy")}</p>
    </div>
    <div className="form-fields portal-form">
      {error && <Alert>{error}</Alert>}
      {!active && <section className="compact-channel-grid">
        {card("whatsapp_cloud", t("channels.whatsappCloud.title"), <MessageCircle size={20} />, "whatsapp", t("clients.detail.channelWhatsappAvailable", { name: client.name }), "whatsapp-cloud")}
        {card("whatsapp", t("channels.whatsapp.title"), <QrCode size={20} />, "whatsapp", t("clients.detail.channelWhatsappQrAvailable"), "whatsapp")}
        {card("webchat", t("channels.webchat.title"), <Globe2 size={20} />, "webchat", t("clients.detail.channelWebchatAvailable"), "webchat")}
        {(["instagram", "messenger"] as const).map((provider) => <Fragment key={provider}>{card(
          provider,
          t(`social.${provider}.title`),
          <ChannelIcon channel={provider} size={20} />,
          provider === "instagram" ? "instagram" : "facebook",
          t(`social.${provider}.description`),
          provider,
          t("social.configure"),
        )}</Fragment>)}
        {card("telegram", t("telegram.title"), <ChannelIcon channel="telegram" size={20} />, "telegram", t("telegram.cardCopy"), "telegram")}
      </section>}
      {active === "whatsapp-cloud" && <WhatsAppCloudSetup client={client} onBack={closeChannel} request={request} />}
      {active === "whatsapp" && <WhatsAppSetup client={client} onBack={closeChannel} request={request} />}
      {active === "webchat" && <WebChatSetup client={client} onBack={closeChannel} request={request} />}
      {(active === "instagram" || active === "messenger") && <SocialChannelSetup provider={active} client={client} onBack={closeChannel} request={request} />}
      {active === "telegram" && <TelegramSetup client={client} onBack={closeChannel} request={request} />}
    </div>
  </section>;
}
