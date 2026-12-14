import { BadgeCheck, Facebook, FlaskConical, Globe, Instagram, MessageCircle, Phone, Send } from "lucide-react";
import { api } from "@/lib/api";
import { useT, type I18nKey } from "@/lib/i18n";
import type { Client, SocialChannel, TelegramChannel } from "@/types";

/** What a channel's setup view calls instead of `api` when it runs inside a
 * portal: the same signature, but every path is rewritten to the portal's own
 * channel routes first (see `portalChannelPath`). */
export type ChannelRequest = <T>(path: string, options?: RequestInit) => Promise<T>;

/** What a channel's setup view receives. It opens inside the client's
 * Channels tab — the agency's, or the portal's own — which keeps
 * `?channel=<kind>` in the address while it is open; `onBack` returns to the
 * tab's cards. `request` defaults to the agency API; a portal passes
 * `portalChannelRequest(slug)` so the same screens call its routes. */
export type ChannelSetupProps = { client: Client; onBack: () => void; request?: ChannelRequest };

/** The portal's own path for an agency channel path: the client id segment
 * disappears (the session already names the client) and the agency prefix
 * becomes `/portal/<slug>/channels`. Anything unrecognised passes through
 * unchanged, so a call the portal cannot serve fails loudly instead of
 * quietly reaching an agency API this session has no login for. */
export function portalChannelPath(slug: string, path: string): string {
  const cut = path.indexOf("?");
  const pathname = cut === -1 ? path : path.slice(0, cut);
  const query = cut === -1 ? "" : path.slice(cut);
  const base = `/portal/${slug}/channels`;
  const [head, ...rest] = pathname.split("/").filter(Boolean);
  let target: string | null = null;
  if (head === "social") {
    const [provider, marker, ...tail] = rest;
    target = rest.length === 1 && provider === "config" ? `${base}/social/config`
      : marker === "clients" ? `${base}/${provider}`
      : marker === "oauth" ? `${base}/${provider}/oauth/${tail.join("/")}`
      : marker === "channels" && tail.length ? `${base}/${provider}/${tail.join("/")}`
      : null;
  } else if (head === "webchat") {
    // One widget per client: its routes carry no channel id.
    target = rest[0] === "channels" ? `${base}/webchat` : null;
  } else if (head === "whatsapp" || head === "whatsapp-cloud" || head === "telegram") {
    const [marker, ...tail] = rest;
    target = marker === "clients" ? `${base}/${head}`
      : marker === "channels" && tail.length ? `${base}/${head}/${tail.join("/")}`
      : null;
  }
  return (target ?? pathname) + query;
}

/** The fetcher a portal hands its setup screens: `api` with every path
 * rewritten by `portalChannelPath`. Keep one per slug (in a memo or state) —
 * a fresh identity each render would restart every effect depending on it. */
export function portalChannelRequest(slug: string): ChannelRequest {
  return <T,>(path: string, options?: RequestInit) => api<T>(portalChannelPath(slug, path), options);
}

export const INBOX_CHANNELS = ["whatsapp", "whatsapp_cloud", "instagram", "messenger", "telegram", "widget", "phone", "playground"] as const;
const labels: Record<string, I18nKey> = {
  whatsapp: "inbox.channelWhatsapp",
  whatsapp_cloud: "inbox.channelWhatsappCloud",
  instagram: "social.instagram.title",
  messenger: "social.messenger.title",
  telegram: "telegram.title",
  widget: "inbox.channelWidget",
  phone: "phone.title",
  playground: "inbox.channelPlayground",
};

export function channelLabel(value: string, t: (key: I18nKey) => string): string {
  return labels[value] ? t(labels[value]) : value;
}

export function ChannelIcon({ channel, size = 10 }: { channel: string; size?: number }) {
  const Icon = channel === "instagram" ? Instagram : channel === "messenger" ? Facebook : channel === "telegram" ? Send
    : channel === "whatsapp_cloud" ? BadgeCheck : channel === "widget" ? Globe : channel === "phone" ? Phone
    : channel === "playground" ? FlaskConical : MessageCircle;
  return <Icon size={size} />;
}

/** A channel card's dot: green connected, amber connecting, red disconnected,
 * grey never set up. The words live in the tooltip. */
export type ChannelState = "loading" | "off" | "pending" | "connected" | "disconnected";
export type ChannelStatus = { state: ChannelState; detail?: string };

export function ChannelStateBadge({ state }: { state: ChannelState }) {
  const t = useT();
  if (state === "loading") return null;
  const label = state === "connected" ? t("clients.detail.channelConnected") : state === "pending" ? t("clients.detail.channelPending") : state === "disconnected" ? t("clients.detail.channelDisconnected") : t("clients.detail.channelNotConnected");
  return <i className={`channel-state-dot ${state}`} title={label} aria-label={label} role="img" />;
}

/** The card state for a Meta-ish account: connected when it is enabled and
 * authorized, and its handle as the detail. */
export function socialState(channel: SocialChannel | TelegramChannel | null): ChannelStatus {
  if (!channel) return { state: "off" };
  return { state: channel.is_enabled && channel.status === "connected" ? "connected" : "disconnected", detail: channel.username ? `@${channel.username}` : channel.display_name || "" };
}

/** The card state for a kind with several accounts: connected when any is,
 * pending when any is; the detail is the single account's, or their names. */
export function manyState<T>(items: T[], stateOf: (item: T) => ChannelState, detailOf: (item: T) => string, nameOf: (item: T, n: number) => string, summary: string): ChannelStatus {
  if (!items.length) return { state: "off" };
  const states = items.map(stateOf);
  const state: ChannelState = states.includes("connected") ? "connected" : states.includes("pending") ? "pending" : "disconnected";
  if (items.length === 1) return { state, detail: detailOf(items[0]) };
  const names = items.map((item, index) => nameOf(item, index + 1));
  return { state, detail: items.length <= 3 ? names.join(" \u00b7 ") : summary };
}

/** Channels whose replies wait in a queue and follow the channel's own rules
 * (the Meta inboxes and Telegram bots), as opposed to the WhatsApp lines. */
export function isSocialChannel(channel?: string): boolean {
  return channel === "instagram" || channel === "messenger" || channel === "telegram";
}

/** The last digits of a number, however the provider formatted it. */
export function phoneSuffix(phone?: string | null, digits = 4): string | null {
  const only = (phone || "").replace(/\D/g, "");
  return only.length >= digits ? only.slice(-digits) : null;
}

type NamedAccount = { label?: string | null; phone_number?: string | null; display_name?: string | null; username?: string | null };

/** What to call one of a client's accounts: the operator's label, else the
 * number's last digits or the handle, else ``fallback`` (e.g. "Line 2"). */
export function accountName(channel: NamedAccount, fallback: string): string {
  const label = (channel.label || "").trim();
  if (label) return label;
  const suffix = phoneSuffix(channel.phone_number);
  if (suffix) return `\u00b7\u00b7\u00b7${suffix}`;
  if (channel.username) return `@${channel.username.replace(/^@/, "")}`;
  return channel.display_name || fallback;
}

/** The number or handle an account is known by, with the operator's label
 * beside it when there is one: "+57 321 788 7609 · COL". Before the account
 * is linked there is no number, so the name alone. */
export function accountTitle(channel: NamedAccount, fallback: string): string {
  const label = (channel.label || "").trim();
  const phone = (channel.phone_number || "").trim();
  const primary = phone ? (phone.startsWith("+") ? phone : `+${phone}`)
    : channel.username ? `@${channel.username.replace(/^@/, "")}` : (channel.display_name || "").trim();
  if (!primary) return label || fallback;
  return label && label !== primary ? `${primary} · ${label}` : primary;
}

/** Which of a client's accounts a channel page opens on. `?line=<id>` names
 * one and `?new` starts another; with neither, the first account. */
export function requestedLine(): { line: string | null; adding: boolean } {
  if (typeof window === "undefined") return { line: null, adding: false };
  const params = new URLSearchParams(window.location.search);
  return { line: params.get("line"), adding: params.has("new") };
}

type Translate = (key: I18nKey, vars?: Record<string, string | number>) => string;

/** The state dot tone for Meta's quality rating of a WhatsApp number. */
export function qualityTone(rating?: string | null): "connected" | "pending" | "disconnected" | "off" {
  const value = (rating || "").toUpperCase();
  return value === "GREEN" ? "connected" : value === "YELLOW" ? "pending" : value === "RED" ? "disconnected" : "off";
}

export function qualityLabel(rating: string | null | undefined, t: Translate): string {
  const value = (rating || "").toUpperCase();
  return value === "GREEN" ? t("clients.whatsappCloud.qualityGreen")
    : value === "YELLOW" ? t("clients.whatsappCloud.qualityYellow")
    : value === "RED" ? t("clients.whatsappCloud.qualityRed") : t("clients.whatsappCloud.qualityUnknown");
}

/** Meta's messaging limit tier as a sentence: business-initiated
 * conversations the number may open in 24 hours. */
export function messagingLimitLabel(tier: string | null | undefined, t: Translate): string | null {
  const counts: Record<string, number> = { TIER_50: 50, TIER_250: 250, TIER_1K: 1000, TIER_10K: 10000, TIER_100K: 100000 };
  const value = (tier || "").toUpperCase();
  if (!value) return null;
  if (value === "TIER_UNLIMITED") return t("clients.whatsappCloud.limitUnlimited");
  const count = counts[value];
  return count ? t("clients.whatsappCloud.limitLabel", { n: count.toLocaleString() }) : null;
}

/** Keep the open account in the address, so a reload or a return from a
 * provider's authorization lands on it; `null` while a new one is set up. */
export function rememberLine(id: string | null) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  url.searchParams.delete("new");
  if (id) url.searchParams.set("line", id); else url.searchParams.delete("line");
  window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
}
