"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { API_URL, api, errorMessage } from "../lib/api";
import { C, CodeBlock, ErrorBanner, buttonBase } from "../lib/ui";

interface AgentEvent {
  type: string;
  message?: string;
  agent?: string;
  attempt?: number;
  round?: number;
  max_rounds?: number;
  stage?: string;
  error?: string;
  summary?: string;
  kind?: string;
  slug?: string;
  skills?: Record<string, number>;
  files?: string[] | { path: string; content: string }[];
  fixes?: string[];
  preview_url?: string;
  url?: string;
  tool?: string;
  skill_proposals?: number;
}

const LABELS: Record<string, string> = {
  status: "Statut",
  plan: "Plan",
  tool_call: "Outil",
  agent_step: "Agent",
  files_generated: "Fichiers générés",
  attempt_error: "Tentative en échec",
  attempt_success: "Tentative réussie",
  hitl_required: "Validation requise",
  deployed: "Déployé",
  skill_proposals: "Skills",
  completed: "Terminé",
  failed: "Échec",
  rejected: "Rejeté",
};
const TERMINAL = new Set(["completed", "failed", "rejected"]);

function tone(type: string): string {
  if (type === "attempt_error" || type === "failed" || type === "rejected") return C.bad;
  if (type === "attempt_success" || type === "completed" || type === "deployed") return C.ok;
  if (type === "hitl_required") return C.warn;
  return C.line;
}

type KindChoice = "auto" | "static" | "nextjs" | "fullstack";

export default function GenerateTab({ apiKey }: { apiKey: string }) {
  const [prompt, setPrompt] = useState("Un site vitrine pour une boulangerie artisanale : présentation, produits, horaires et contact.");
  const [kind, setKind] = useState<KindChoice>("auto");
  const [taskId, setTaskId] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [events, setEvents] = useState<AgentEvent[]>([]);
  const [hitl, setHitl] = useState<AgentEvent | null>(null);
  const [feedback, setFeedback] = useState("");
  const [result, setResult] = useState<AgentEvent | null>(null);
  const [isRunning, setIsRunning] = useState(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const sourceRef = useRef<EventSource | null>(null);

  const closeStream = useCallback(() => {
    sourceRef.current?.close();
    sourceRef.current = null;
  }, []);
  useEffect(() => closeStream, [closeStream]);

  const openStream = useCallback(
    (id: string, tk: string) => {
      closeStream();
      const source = new EventSource(`${API_URL}/api/tasks/${id}/stream?token=${encodeURIComponent(tk)}`);
      sourceRef.current = source;

      source.onmessage = (msg) => {
        const data: AgentEvent = JSON.parse(msg.data);
        setEvents((prev) => [...prev, data]);
        if (data.type === "hitl_required") setHitl(data);
        if (data.type === "agent_step") setHitl(null);
        if (TERMINAL.has(data.type)) {
          setResult(data);
          setHitl(null);
          setIsRunning(false);
          closeStream();
        }
      };
      // EventSource se reconnecte seul (Last-Event-ID) : on n'abandonne que si le navigateur ferme définitivement.
      source.onerror = () => {
        if (source.readyState === EventSource.CLOSED) {
          setIsRunning(false);
          setError("Connexion au flux perdue. Relance la tâche.");
        }
      };
    },
    [closeStream]
  );

  const start = async () => {
    setEvents([]);
    setHitl(null);
    setResult(null);
    setError(null);
    setFeedback("");
    setIsRunning(true);
    try {
      const { task_id, token: tk } = await api<{ task_id: string; token: string }>("/api/tasks", apiKey, {
        method: "POST",
        body: JSON.stringify({ prompt, kind }),
      });
      setTaskId(task_id);
      setToken(tk);
      openStream(task_id, tk);
    } catch (e) {
      setIsRunning(false);
      setError(`Impossible de lancer la tâche : ${errorMessage(e)}`);
    }
  };

  const decide = async (approved: boolean, abort = false) => {
    if (!taskId || !token) return;
    setIsSending(true);
    setError(null);
    try {
      await api(`/api/tasks/${taskId}/approve?token=${encodeURIComponent(token)}`, apiKey, {
        method: "POST",
        body: JSON.stringify({ approved, feedback, abort }),
      });
      setHitl(null);
      setFeedback("");
    } catch (e) {
      setError(`Décision non envoyée : ${errorMessage(e)}`);
    } finally {
      setIsSending(false);
    }
  };

  const hitlFiles = (hitl?.files ?? []) as { path: string; content: string }[];

  return (
    <div>
      <section style={{ display: "flex", gap: 12, marginBottom: 20, flexWrap: "wrap" }}>
        <label htmlFor="prompt" style={{ position: "absolute", left: -9999 }}>
          Description du site
        </label>
        <textarea
          id="prompt"
          rows={3}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          disabled={isRunning}
          style={{ flex: "1 1 420px", padding: 12, borderRadius: 8, border: `1px solid ${C.line}`, fontSize: 15, lineHeight: 1.5, fontFamily: "inherit", resize: "vertical", background: C.panel, color: C.ink }}
        />
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <label htmlFor="kind" style={{ position: "absolute", left: -9999 }}>
            Type de site
          </label>
          <select
            id="kind"
            value={kind}
            onChange={(e) => setKind(e.target.value as KindChoice)}
            disabled={isRunning}
            style={{ padding: 10, borderRadius: 6, border: `1px solid ${C.line}`, fontSize: 14, background: C.panel, color: C.ink }}
          >
            <option value="auto">Type : automatique</option>
            <option value="static">HTML statique</option>
            <option value="nextjs">Next.js</option>
            <option value="fullstack">Python + Next.js</option>
          </select>
          <button
            onClick={start}
            disabled={isRunning || prompt.trim().length < 3}
            style={{ ...buttonBase, background: C.accent, color: "#fff", minHeight: 44 }}
          >
            {isRunning ? "En cours…" : "Générer le site"}
          </button>
        </div>
      </section>

      {error && <ErrorBanner message={error} />}

      {hitl && (
        <section aria-live="polite" style={{ background: C.warnBg, border: `2px solid ${C.warn}`, borderRadius: 10, padding: 20, marginBottom: 24 }}>
          <h2 style={{ margin: "0 0 4px", fontSize: 18, color: C.warn }}>
            Ta validation est requise
            {hitl.round && hitl.max_rounds ? ` (tour ${hitl.round}/${hitl.max_rounds})` : ""}
          </h2>
          <p style={{ margin: "0 0 12px" }}>{hitl.summary}</p>

          {hitl.preview_url && (
            <>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <strong style={{ fontSize: 14 }}>Aperçu (sandbox)</strong>
                <a href={hitl.preview_url} target="_blank" rel="noreferrer" style={{ color: C.accent, fontSize: 14 }}>
                  Ouvrir dans un onglet
                </a>
              </div>
              <iframe
                title="Aperçu du site"
                src={hitl.preview_url}
                style={{ width: "100%", height: 420, border: `1px solid ${C.line}`, borderRadius: 8, background: "#fff" }}
              />
              <p style={{ margin: "6px 0 0", fontSize: 13, color: C.muted }}>
                Si l&apos;aperçu reste vide, ton navigateur ne résout peut-être pas les sous-domaines *.localhost : ouvre le lien dans un onglet.
              </p>
            </>
          )}

          <details style={{ marginTop: 12 }}>
            <summary style={{ cursor: "pointer", fontSize: 14, color: C.accent }}>Voir les fichiers ({hitlFiles.length})</summary>
            {hitlFiles.map((f) => (
              <div key={f.path} style={{ marginTop: 8 }}>
                <div style={{ fontSize: 13, color: C.muted }}>{f.path}</div>
                <CodeBlock>{f.content}</CodeBlock>
              </div>
            ))}
          </details>

          <label htmlFor="feedback" style={{ display: "block", margin: "16px 0 6px", fontSize: 14, fontWeight: 600 }}>
            Commentaire (transmis à l&apos;agent en cas de rejet)
          </label>
          <input
            id="feedback"
            type="text"
            value={feedback}
            onChange={(e) => setFeedback(e.target.value)}
            placeholder="Ex. plus de contraste, ajoute une section tarifs"
            style={{ width: "100%", boxSizing: "border-box", padding: 10, borderRadius: 6, border: `1px solid ${C.line}`, fontSize: 15, background: C.panel, color: C.ink }}
          />
          <div style={{ display: "flex", gap: 10, marginTop: 14, flexWrap: "wrap" }}>
            <button onClick={() => decide(true)} disabled={isSending} style={{ ...buttonBase, background: C.ok, color: "#fff" }}>
              Approuver et déployer
            </button>
            <button onClick={() => decide(false)} disabled={isSending} style={{ ...buttonBase, background: C.panel, color: C.ink, borderColor: C.line }}>
              Rejeter et corriger
            </button>
            <button onClick={() => decide(false, true)} disabled={isSending} style={{ ...buttonBase, background: C.panel, color: C.bad, borderColor: `${C.bad}66` }}>
              Abandonner
            </button>
          </div>
        </section>
      )}

      {result && (
        <section
          role="status"
          style={{
            background: result.type === "completed" ? C.okBg : C.badBg,
            border: `2px solid ${result.type === "completed" ? C.ok : C.bad}`,
            borderRadius: 10,
            padding: 20,
            marginBottom: 24,
          }}
        >
          <h2 style={{ margin: "0 0 8px", fontSize: 20, color: result.type === "completed" ? C.ok : C.bad }}>{LABELS[result.type]}</h2>
          {result.url ? (
            <p style={{ margin: 0 }}>
              Ton site est en ligne :{" "}
              <a href={result.url} target="_blank" rel="noreferrer" style={{ color: C.accent, fontWeight: 600 }}>
                {result.url}
              </a>
            </p>
          ) : (
            <p style={{ margin: 0, whiteSpace: "pre-wrap" }}>{result.message}</p>
          )}
          {!!result.skill_proposals && (
            <p style={{ margin: "10px 0 0", color: C.muted }}>
              L&apos;agent propose {result.skill_proposals} amélioration(s) de ses skills : onglet « Skills » pour les relire.
            </p>
          )}
        </section>
      )}

      {events.length > 0 && (
        <section>
          <h2 style={{ fontSize: 16, margin: "0 0 10px" }}>Journal d&apos;exécution</h2>
          <ol style={{ listStyle: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 8 }}>
            {events.map((ev, idx) => (
              <li key={idx} style={{ background: C.panel, border: `1px solid ${C.line}`, borderLeft: `4px solid ${tone(ev.type)}`, borderRadius: 6, padding: "10px 14px" }}>
                <div style={{ fontSize: 13, fontWeight: 600, color: C.muted }}>
                  {LABELS[ev.type] ?? ev.type}
                  {ev.tool ? ` · ${ev.tool}` : ""}
                  {ev.agent ? ` · ${ev.agent}` : ""}
                  {ev.stage ? ` · ${ev.stage}` : ""}
                  {ev.attempt ? ` · tentative ${ev.attempt}` : ""}
                </div>
                {ev.type === "plan" && (
                  <p style={{ margin: "4px 0 0" }}>
                    {ev.kind} · <code>{ev.slug}</code> · {ev.summary}
                    <br />
                    <span style={{ color: C.muted, fontSize: 14 }}>
                      Skills chargés : {Object.entries(ev.skills ?? {}).map(([n, v]) => `${n} v${v}`).join(", ") || "aucun"}
                    </span>
                  </p>
                )}
                {ev.message && <p style={{ margin: "4px 0 0" }}>{ev.message}</p>}
                {ev.type === "files_generated" && (
                  <p style={{ margin: "4px 0 0", fontSize: 14 }}>
                    {ev.summary} <span style={{ color: C.muted }}>({(ev.files as string[]).join(", ")})</span>
                    {ev.fixes && ev.fixes.length > 0 && (
                      <span style={{ display: "block", color: C.muted }}>Corrections automatiques : {ev.fixes.join(" ")}</span>
                    )}
                  </p>
                )}
                {ev.error && <CodeBlock danger>{ev.error}</CodeBlock>}
              </li>
            ))}
          </ol>
        </section>
      )}
    </div>
  );
}
