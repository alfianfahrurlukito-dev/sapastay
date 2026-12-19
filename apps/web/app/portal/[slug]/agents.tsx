"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, Bot, CheckCircle2, FileText, ImageIcon, LoaderCircle, Pencil, Plus, UploadCloud, XCircle } from "lucide-react";
import { Alert } from "@/components/ui";
import { api, apiUrl, messageFrom } from "@/lib/api";
import { useT } from "@/lib/i18n";
import type { KnowledgeDocument, MediaAsset, PortalAgent, QAPair } from "@/types";

type Draft = {
  name: string;
  instructions: string;
  personality: string;
  brief_summary: string;
  brief_products: string;
  brief_audience: string;
  brief_policies: string;
  brief_dos: string;
  brief_donts: string;
  is_active: boolean;
  sapa_tier: string;
};

const emptyDraft: Draft = {
  name: "",
  instructions: "",
  personality: "",
  brief_summary: "",
  brief_products: "",
  brief_audience: "",
  brief_policies: "",
  brief_dos: "",
  brief_donts: "",
  is_active: true,
  sapa_tier: "starter",
};

const SAPA_TIERS = [
  { key: "starter", label: "portal.settings.agents.tierStarter", hint: "portal.settings.agents.tierStarterCopy" },
  { key: "pro", label: "portal.settings.agents.tierPro", hint: "portal.settings.agents.tierProCopy" },
  { key: "max", label: "portal.settings.agents.tierMax", hint: "portal.settings.agents.tierMaxCopy" },
] as const;

function draftOf(agent: PortalAgent): Draft {
  return {
    name: agent.name,
    instructions: agent.instructions,
    personality: agent.personality,
    brief_summary: agent.brief_summary,
    brief_products: agent.brief_products,
    brief_audience: agent.brief_audience,
    brief_policies: agent.brief_policies,
    brief_dos: agent.brief_dos,
    brief_donts: agent.brief_donts,
    is_active: agent.is_active,
    sapa_tier: agent.sapa_tier || "starter",
  };
}

/** The business's agents, set up from the portal. How an agent speaks (the
 * form) and what it knows (PDFs, files, Q&A) live here; its model and provider
 * stay the agency's. The property profile from the Profile tab is combined
 * into every reply server-side, so this never re-enters those facts. */
export function AgentsView({ slug }: { slug: string }) {
  const t = useT();
  const [agents, setAgents] = useState<PortalAgent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    try {
      const list = await api<PortalAgent[]>(`/portal/${slug}/agents`);
      setAgents(list);
      setError(null);
    } catch (err) {
      setError(messageFrom(err));
    }
  }, [slug]);

  useEffect(() => { load(); }, [load]);

  if (error && !agents) return <Alert>{error}</Alert>;
  if (!agents) return <p className="muted">{t("common.loading")}</p>;

  if (creating) {
    return (
      <AgentForm
        slug={slug}
        initial={emptyDraft}
        onBack={() => setCreating(false)}
        onSaved={async (saved) => { await load(); setOpenId(saved.id); setCreating(false); }}
      />
    );
  }

  if (openId) {
    const agent = agents.find((item) => item.id === openId);
    if (agent) {
      return (
        <AgentForm
          slug={slug}
          initial={draftOf(agent)}
          agentId={agent.id}
          onBack={() => setOpenId(null)}
          onSaved={async (saved) => { await load(); setOpenId(saved.id); }}
        />
      );
    }
  }

  return (
    <section className="form-section">
      <div className="section-copy">
        <h2>{t("portal.settings.agents.title")}</h2>
        <p>{t("portal.settings.agents.copy")}</p>
      </div>
      <div className="form-fields">
        <div className="panel-head">
          <div />
          <button type="button" className="button primary" onClick={() => setCreating(true)}>
            <Plus size={15} /> {t("portal.settings.agents.newAgent")}
          </button>
        </div>
        {agents.length ? (
          <div className="compact-list">
            {agents.map((agent) => (
              <button type="button" key={agent.id} className="compact-row" onClick={() => setOpenId(agent.id)}>
                <span className="agent-avatar"><Bot size={18} /></span>
                <span>
                  <strong>{agent.name}</strong>
                  <small>
                    {agent.is_active ? t("portal.settings.agents.active") : t("portal.settings.agents.inactive")}
                    {" · "}
                    {SAPA_TIERS.find((tier) => tier.key === (agent.sapa_tier || "starter"))?.key === "pro"
                      ? t("portal.settings.agents.tierPro")
                      : SAPA_TIERS.find((tier) => tier.key === (agent.sapa_tier || "starter"))?.key === "max"
                      ? t("portal.settings.agents.tierMax")
                      : t("portal.settings.agents.tierStarter")}
                  </small>
                </span>
              </button>
            ))}
          </div>
        ) : (
          <div className="inline-empty">
            <Bot size={24} />
            <div>
              <strong>{t("portal.settings.agents.emptyTitle")}</strong>
              <span>{t("portal.settings.agents.emptyCopy")}</span>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}

function AgentForm({ slug, initial, agentId, onBack, onSaved }: {
  slug: string;
  initial: Draft;
  agentId?: string;
  onBack: () => void;
  onSaved: (agent: PortalAgent) => void;
}) {
  const t = useT();
  const [draft, setDraft] = useState<Draft>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const set = (key: keyof Draft) => (event: { target: { value: string; type?: string; checked?: boolean } }) => {
    const value = event.target.type === "checkbox" ? event.target.checked : event.target.value;
    setDraft((prev) => ({ ...prev, [key]: value }));
    setSaved(false);
  };

  async function save(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const agent = agentId
        ? await api<PortalAgent>(`/portal/${slug}/agents/${agentId}`, { method: "PATCH", body: JSON.stringify(draft) })
        : await api<PortalAgent>(`/portal/${slug}/agents`, { method: "POST", body: JSON.stringify(draft) });
      setDraft(draftOf(agent));
      setSaved(true);
      onSaved(agent);
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="form-section">
      <button type="button" className="text-link" onClick={onBack}>
        <ArrowLeft size={15} /> {t("portal.settings.agents.back")}
      </button>
      <div className="agent-editor portal-form">
        <form className="form-fields" onSubmit={save}>
          <label>
            {t("portal.settings.agents.name")}
            <input value={draft.name} onChange={set("name")} required />
          </label>
          <label>
            {t("portal.settings.agents.instructions")}
            <textarea rows={4} value={draft.instructions} onChange={set("instructions")} />
          </label>
          <div className="form-grid">
            <label>
              {t("portal.settings.agents.personality")}
              <textarea rows={3} value={draft.personality} onChange={set("personality")} />
            </label>
            <label>
              {t("portal.settings.agents.summary")}
              <textarea rows={3} value={draft.brief_summary} onChange={set("brief_summary")} />
            </label>
          </div>
          <div className="form-grid">
            <label>
              {t("portal.settings.agents.products")}
              <textarea rows={3} value={draft.brief_products} onChange={set("brief_products")} />
            </label>
            <label>
              {t("portal.settings.agents.audience")}
              <textarea rows={3} value={draft.brief_audience} onChange={set("brief_audience")} />
            </label>
          </div>
          <label>
            {t("portal.settings.agents.policies")}
            <textarea rows={2} value={draft.brief_policies} onChange={set("brief_policies")} />
          </label>
          <div className="form-grid">
            <label>
              {t("portal.settings.agents.dos")}
              <textarea rows={3} value={draft.brief_dos} onChange={set("brief_dos")} />
            </label>
            <label>
              {t("portal.settings.agents.donts")}
              <textarea rows={3} value={draft.brief_donts} onChange={set("brief_donts")} />
            </label>
          </div>
          <fieldset className="sapa-tier-picker">
            <legend>{t("portal.settings.agents.tierTitle")}</legend>
            <p>{t("portal.settings.agents.tierCopy")}</p>
            <div className="sapa-tier-options">
              {SAPA_TIERS.map((tier) => (
                <label key={tier.key} className={`sapa-tier-option${draft.sapa_tier === tier.key ? " selected" : ""}`}>
                  <input
                    type="radio"
                    name="sapa_tier"
                    value={tier.key}
                    checked={draft.sapa_tier === tier.key}
                    onChange={() => { setDraft((prev) => ({ ...prev, sapa_tier: tier.key })); setSaved(false); }}
                  />
                  <span>
                    <strong>{t(tier.label)}</strong>
                    <small>{t(tier.hint)}</small>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>
          <label className="switch-row">
            <span><strong>{draft.is_active ? t("portal.settings.agents.active") : t("portal.settings.agents.inactive")}</strong></span>
            <input type="checkbox" checked={draft.is_active} onChange={set("is_active")} />
          </label>
          {error && <Alert>{error}</Alert>}
          <div className="form-actions">
            {saved && <span className="field-help">{t("portal.settings.agents.saved")}</span>}
            <button className="button primary" disabled={busy || !draft.name.trim()}>
              {busy ? <LoaderCircle className="spin" size={16} /> : null} {t("portal.settings.agents.save")}
            </button>
          </div>
        </form>
        {agentId && <AgentKnowledge slug={slug} agentId={agentId} />}
      </div>
    </section>
  );
}

function mediaSize(asset: MediaAsset): string {
  if (asset.size_bytes < 1024) return `${asset.size_bytes} B`;
  if (asset.size_bytes < 1024 * 1024) return `${Math.round(asset.size_bytes / 1024)} KB`;
  return `${(asset.size_bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** What the agent knows: the same documents, files and Q&A the agency editor
 * holds, driven through the portal's own routes. */
function AgentKnowledge({ slug, agentId }: { slug: string; agentId: string }) {
  const t = useT();
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [media, setMedia] = useState<MediaAsset[]>([]);
  const [qaPairs, setQaPairs] = useState<QAPair[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [mediaFile, setMediaFile] = useState<File | null>(null);
  const [mediaName, setMediaName] = useState("");
  const [mediaDescription, setMediaDescription] = useState("");
  const [mediaEditing, setMediaEditing] = useState<{ id: string; name: string; description: string } | null>(null);
  const base = `/portal/${slug}/agents/${agentId}`;

  const fileRef = useRef<HTMLInputElement>(null);
  const mediaRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const [docs, files, qa] = await Promise.all([
        api<KnowledgeDocument[]>(`${base}/documents`),
        api<MediaAsset[]>(`${base}/media`),
        api<QAPair[]>(`${base}/qa`),
      ]);
      setDocuments(docs); setMedia(files); setQaPairs(qa);
    } catch (err) {
      setError(messageFrom(err));
    }
  }, [base]);

  useEffect(() => { load(); }, [load]);

  async function upload(file: File | undefined) {
    if (!file) return;
    setBusy(true); setError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const doc = await api<KnowledgeDocument>(`${base}/documents`, { method: "POST", body: form });
      setDocuments((prev) => [doc, ...prev]);
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  async function removeDocument(doc: KnowledgeDocument) {
    setBusy(true); setError(null);
    try {
      await api(`${base}/documents/${doc.id}`, { method: "DELETE" });
      setDocuments((prev) => prev.filter((item) => item.id !== doc.id));
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  async function addMedia(event: FormEvent) {
    event.preventDefault();
    if (!mediaFile) return;
    setBusy(true); setError(null);
    try {
      const form = new FormData();
      form.append("file", mediaFile);
      form.append("name", mediaName);
      form.append("description", mediaDescription);
      const asset = await api<MediaAsset>(`${base}/media`, { method: "POST", body: form });
      setMedia((prev) => [...prev, asset]);
      setMediaFile(null); setMediaName(""); setMediaDescription("");
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  async function saveMedia(event: FormEvent) {
    event.preventDefault();
    if (!mediaEditing) return;
    setBusy(true); setError(null);
    try {
      const updated = await api<MediaAsset>(`${base}/media/${mediaEditing.id}`, {
        method: "PATCH",
        body: JSON.stringify({ name: mediaEditing.name, description: mediaEditing.description }),
      });
      setMedia((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      setMediaEditing(null);
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  async function removeMedia(asset: MediaAsset) {
    setBusy(true); setError(null);
    try {
      await api(`${base}/media/${asset.id}`, { method: "DELETE" });
      setMedia((prev) => prev.filter((item) => item.id !== asset.id));
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  async function addQA(event: FormEvent) {
    event.preventDefault();
    const form = new FormData(event.currentTarget as HTMLFormElement);
    const question = String(form.get("question") || "").trim();
    const answer = String(form.get("answer") || "").trim();
    if (!question || !answer) return;
    setBusy(true); setError(null);
    try {
      const pair = await api<QAPair>(`${base}/qa`, { method: "POST", body: JSON.stringify({ question, answer }) });
      setQaPairs((prev) => [...prev, pair]);
      (event.currentTarget as HTMLFormElement).reset();
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  async function removeQA(pair: QAPair) {
    setBusy(true); setError(null);
    try {
      await api(`${base}/qa/${pair.id}`, { method: "DELETE" });
      setQaPairs((prev) => prev.filter((item) => item.id !== pair.id));
    } catch (err) {
      setError(messageFrom(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="knowledge-stack">
      {error && <Alert>{error}</Alert>}

      <section className="panel documents-panel">
        <div className="panel-head"><div><h3>{t("portal.settings.agents.knowledgeTitle")}</h3><p>{t("portal.settings.agents.knowledgeCopy")}</p></div></div>
        <button className="dropzone" onClick={() => fileRef.current?.click()} disabled={busy}>
          <span><UploadCloud size={24} /></span>
          <strong>{busy ? t("portal.settings.agents.processing") : t("portal.settings.agents.uploadPdf")}</strong>
          <small>{t("portal.settings.agents.uploadHint")}</small>
        </button>
        <input ref={fileRef} type="file" accept="application/pdf,.pdf" hidden onChange={(e) => upload(e.target.files?.[0])} />
        <div className="documents-list">
          {documents.map((doc) => (
            <div className="document-row" key={doc.id}>
              <span className={`document-icon ${doc.status}`}><FileText size={19} /></span>
              <div>
                <strong>{doc.filename}</strong>
                <small>{doc.status === "processed" ? t("portal.settings.agents.charsExtracted", { count: doc.character_count.toLocaleString() }) : doc.error_message}</small>
              </div>
              <span className={`document-status ${doc.status}`}>
                {doc.status === "processed" ? <><CheckCircle2 size={14} /> {t("portal.settings.agents.processed")}</> : <><XCircle size={14} /> {t("portal.settings.agents.error")}</>}
              </span>
              <button type="button" className="icon-button danger-icon" onClick={() => removeDocument(doc)} disabled={busy} title={t("portal.settings.agents.delete")}><XCircle size={16} /></button>
            </div>
          ))}
          {!documents.length && <div className="inline-empty slim"><FileText size={22} /><div><strong>{t("portal.settings.agents.noDocuments")}</strong></div></div>}
        </div>
      </section>

      <section className="panel documents-panel">
        <div className="panel-head"><div><h3>{t("portal.settings.agents.mediaTitle")}</h3><p>{t("portal.settings.agents.mediaCopy")}</p></div></div>
        <form className="media-form" onSubmit={addMedia}>
          <button type="button" className={`button secondary media-pick${mediaFile ? " media-file-picked" : ""}`} onClick={() => mediaRef.current?.click()} disabled={busy}>
            <UploadCloud size={15} /> <span>{mediaFile ? mediaFile.name : t("portal.settings.agents.uploadPdf")}</span>
          </button>
          <input ref={mediaRef} type="file" accept="image/jpeg,image/png,image/webp,image/gif,application/pdf,.jpg,.jpeg,.png,.webp,.gif,.pdf" hidden onChange={(e) => setMediaFile(e.target.files?.[0] ?? null)} />
          <label>{t("portal.settings.agents.mediaNamePlaceholder")}<input value={mediaName} onChange={(e) => setMediaName(e.target.value)} maxLength={80} required placeholder={t("portal.settings.agents.mediaNamePlaceholder")} /></label>
          <label>{t("portal.settings.agents.mediaDescriptionPlaceholder")}<input value={mediaDescription} onChange={(e) => setMediaDescription(e.target.value)} maxLength={300} placeholder={t("portal.settings.agents.mediaDescriptionPlaceholder")} /></label>
          <button className="button secondary align-start" disabled={busy || !mediaFile || !mediaName.trim()}><Plus size={15} /> {t("portal.settings.agents.mediaAdd")}</button>
        </form>
        <div className="documents-list">
          {media.map((asset) => (
            <div className="document-row media-row" key={asset.id}>
              {asset.kind === "image" ? <img className="media-thumb" src={apiUrl(`/portal/${slug}/agents/${agentId}/media/${asset.id}/content`)} alt="" /> : <span className="document-icon"><FileText size={19} /></span>}
              {mediaEditing?.id === asset.id ? (
                <>
                  <form className="media-edit" onSubmit={saveMedia}>
                    <input value={mediaEditing.name} onChange={(e) => setMediaEditing({ ...mediaEditing, name: e.target.value })} maxLength={80} required placeholder={t("portal.settings.agents.mediaNamePlaceholder")} autoFocus />
                    <input value={mediaEditing.description} onChange={(e) => setMediaEditing({ ...mediaEditing, description: e.target.value })} maxLength={300} placeholder={t("portal.settings.agents.mediaDescriptionPlaceholder")} />
                    <button className="button secondary" disabled={busy || !mediaEditing.name.trim()}>{t("portal.settings.agents.savedShort")}</button>
                  </form>
                  <button type="button" className="icon-button" onClick={() => setMediaEditing(null)} title={t("portal.settings.agents.cancel")}><XCircle size={16} /></button>
                </>
              ) : (
                <>
                  <div><strong>{asset.name}</strong><small>{asset.description} · {asset.filename} · {mediaSize(asset)}</small></div>
                  <button type="button" className="icon-button" onClick={() => setMediaEditing({ id: asset.id, name: asset.name, description: asset.description })} disabled={busy} title={t("portal.settings.agents.savedShort")}><Pencil size={15} /></button>
                  <button type="button" className="icon-button danger-icon" onClick={() => removeMedia(asset)} disabled={busy} title={t("portal.settings.agents.delete")}><XCircle size={16} /></button>
                </>
              )}
            </div>
          ))}
          {!media.length && <div className="inline-empty slim"><ImageIcon size={22} /><div><strong>{t("portal.settings.agents.mediaEmpty")}</strong></div></div>}
        </div>
      </section>

      <section className="panel">
        <div className="panel-head"><div><h3>{t("portal.settings.agents.qaTitle")}</h3><p>{t("portal.settings.agents.qaCopy")}</p></div></div>
        <form className="qa-form" onSubmit={addQA}>
          <input name="question" required placeholder={t("portal.settings.agents.qaQuestionPlaceholder")} />
          <textarea name="answer" rows={2} required placeholder={t("portal.settings.agents.qaAnswerPlaceholder")} />
          <button className="button secondary align-start" disabled={busy}><Plus size={15} /> {t("portal.settings.agents.qaAdd")}</button>
        </form>
        <div className="qa-list">
          {qaPairs.map((pair) => (
            <div className="qa-item" key={pair.id}>
              <div><strong>{pair.question}</strong><small>{pair.answer}</small></div>
              <button type="button" className="icon-button danger-icon" onClick={() => removeQA(pair)} disabled={busy} title={t("portal.settings.agents.delete")}><XCircle size={16} /></button>
            </div>
          ))}
          {!qaPairs.length && <div className="inline-empty slim"><div><strong>{t("portal.settings.agents.qaEmpty")}</strong></div></div>}
        </div>
      </section>
    </div>
  );
}
