"use client";

import { useState } from "react";
import { Bot, FileText, Info, MessageSquareText, Plug, Tag, Users, Wallet } from "lucide-react";
import { SectionTabs, type SectionTab } from "@/components/section-tabs";
import { useT } from "@/lib/i18n";
import { AgentsView } from "./agents";
import { BillingView } from "./billing";
import { CannedRepliesView } from "./canned";
import { ChannelsView } from "./channels";
import { ProfileView } from "./profile";
import { TagsView } from "./tags";
import { TeamsView } from "./teams";
import { TemplatesView } from "./templates";

type Tab = "teams" | "tags" | "canned" | "templates" | "billing" | "profile" | "channels" | "agents";
const MANAGES: Record<Tab, string> = { teams: "teams.manage", tags: "tags.manage", canned: "canned.manage", templates: "templates.manage", billing: "billing.manage", profile: "profile.manage", channels: "channels.manage", agents: "agents.manage" };

/** Whether the person can manage anything here. Someone who cannot has no
 * Settings on a desktop: their own preferences live in the account menu. */
export function hasSettingsTabs(can: (key: string) => boolean): boolean {
  return Object.values(MANAGES).some(can);
}

/** What the business configures, in tabs. A tab shows only to someone whose
 * role can manage it; the person's own preferences are in the account menu. */
export function SettingsView({ slug, templatesSupported, can, tab: initialTab, onTab }: { slug: string; templatesSupported: boolean; can: (key: string) => boolean; tab?: string; onTab?: (tab: Tab) => void }) {
  const t = useT();
  const allowed = (Object.keys(MANAGES) as Tab[]).filter((key) => can(MANAGES[key]));
  const [currentTab, setCurrentTab] = useState<Tab | undefined>(allowed.includes(initialTab as Tab) ? initialTab as Tab : allowed[0]);
  const base = `/portal/${slug}`;

  const setTab = (next: Tab) => { setCurrentTab(next); onTab?.(next); };
  // SectionTabs keeps the strip on a desktop and pages through it on a phone.
  if (!currentTab) return null;
  const tabs: SectionTab<Tab>[] = [
    ...(can("profile.manage") ? [{ id: "profile" as const, label: t("portal.settings.profile.title"), icon: Info }] : []),
    ...(can("agents.manage") ? [{ id: "agents" as const, label: t("portal.settings.agents.title"), icon: Bot }] : []),
    ...(can("channels.manage") ? [{ id: "channels" as const, label: t("portal.settings.channels.title"), icon: Plug }] : []),
    ...(can("teams.manage") ? [{ id: "teams" as const, label: t("portal.inbox.nav.teams"), icon: Users }] : []),
    ...(can("tags.manage") ? [{ id: "tags" as const, label: t("portal.contacts.tags.manageTitle"), icon: Tag }] : []),
    ...(can("canned.manage") ? [{ id: "canned" as const, label: t("portal.canned.manageTitle"), icon: MessageSquareText }] : []),
    ...(can("templates.manage") ? [{ id: "templates" as const, label: t("portal.inbox.nav.templates"), icon: FileText }] : []),
    ...(can("billing.manage") ? [{ id: "billing" as const, label: t("portal.billing.nav"), icon: Wallet }] : []),
  ];
  return <div className="portal-settings">
    <SectionTabs<Tab> tabs={tabs} value={currentTab} onChange={setTab} />
    {currentTab === "profile" && can("profile.manage") && <ProfileView slug={slug} canManage={can("profile.manage")} />}
    {currentTab === "agents" && can("agents.manage") && <AgentsView slug={slug} />}
    {currentTab === "channels" && can("channels.manage") && <ChannelsView slug={slug} />}
    {currentTab === "teams" && can("teams.manage") && <TeamsView base={base} canManage />}
    {currentTab === "tags" && can("tags.manage") && <TagsView base={`${base}/tags`} canManage />}
    {currentTab === "canned" && can("canned.manage") && <CannedRepliesView slug={slug} canManage />}
    {currentTab === "templates" && can("templates.manage") && <section className="form-section"><div className="section-copy"><h2>{t("portal.inbox.nav.templates")}</h2><p>{t("portal.settings.templatesCopy")}</p></div><div className="form-fields"><TemplatesView base={base} supported={templatesSupported} canManage /></div></section>}
    {currentTab === "billing" && can("billing.manage") && <BillingView slug={slug} />}
  </div>;
}
