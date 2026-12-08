"use client";

import React, { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../lib/api";
import { C, ErrorBanner, buttonBase, card } from "../lib/ui";

interface Skill {
  name: string;
  description: string;
  version: number;
  body: string;
}
interface Proposal {
  id: string;
  skill: string;
  action: "append" | "create";
  content: string;
  rationale: string;
  description: string;
  created_at: string;
}
interface Aggregate {
  tasks: number;
  success_rate: number;
  avg_attempts: number;
  avg_human_rounds: number;
}
interface Metrics {
  total_tasks: number;
  by_kind: Record<string, Aggregate>;
  by_skill_version: Record<string, Aggregate>;
}

function MetricsTable({ title, rows }: { title: string; rows: Record<string, Aggregate> }) {
  const entries = Object.entries(rows);
  if (entries.length === 0) return null;
  const cell: React.CSSProperties = { padding: "6px 10px", textAlign: "left", borderBottom: `1px solid ${C.line}`, fontSize: 14 };
  return (
    <div style={{ marginTop: 12 }}>
      <strong style={{ fontSize: 14 }}>{title}</strong>
      <div style={{ overflowX: "auto" }}>
        <table style={{ borderCollapse: "collapse", width: "100%", marginTop: 6 }}>
          <thead>
            <tr style={{ color: C.muted }}>
              <th style={cell}>Clé</th>
              <th style={cell}>Tâches</th>
              <th style={cell}>Succès</th>
              <th style={cell}>Tentatives moy.</th>
              <th style={cell}>Tours humains moy.</th>
            </tr>
          </thead>
          <tbody>
            {entries.map(([key, a]) => (
              <tr key={key}>
                <td style={cell}>{key}</td>
                <td style={cell}>{a.tasks}</td>
                <td style={cell}>{Math.round(a.success_rate * 100)} %</td>
                <td style={cell}>{a.avg_attempts}</td>
                <td style={cell}>{a.avg_human_rounds}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function SkillsTab({ apiKey }: { apiKey: string }) {
  const [skills, setSkills] = useState<Skill[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [s, p, m] = await Promise.all([
        api<Skill[]>("/api/skills", apiKey),
        api<Proposal[]>("/api/skill-proposals?status=pending", apiKey),
        api<Metrics>("/api/metrics", apiKey),
      ]);
      setSkills(s);
      setProposals(p);
      setMetrics(m);
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [apiKey]);

  useEffect(() => {
    void load();
  }, [load]);

  const decide = async (id: string, verb: "accept" | "reject") => {
    setBusy(id);
    try {
      await api(`/api/skill-proposals/${id}/${verb}`, apiKey, { method: "POST" });
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 24 }}>
      {error && <ErrorBanner message={error} />}

      <section>
        <h2 style={{ fontSize: 18, margin: "0 0 4px" }}>Mises à jour proposées ({proposals.length})</h2>
        <p style={{ margin: "0 0 12px", color: C.muted, fontSize: 14 }}>
          Le Curator ne modifie jamais un skill lui-même : chaque leçon attend ta validation. L&apos;ancienne version est archivée.
        </p>
        {proposals.length === 0 && <p style={{ color: C.muted }}>Aucune proposition en attente.</p>}
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {proposals.map((p) => (
            <div key={p.id} style={card}>
              <div style={{ fontSize: 13, color: C.muted }}>
                {p.action === "create" ? "Nouveau skill" : "Ajout au skill"} <strong>{p.skill}</strong> · {p.created_at}
              </div>
              {p.description && <div style={{ fontSize: 14, marginTop: 4 }}>{p.description}</div>}
              <p style={{ margin: "8px 0", padding: 10, background: C.okBg, borderLeft: `3px solid ${C.ok}`, borderRadius: 4 }}>{p.content}</p>
              {p.rationale && <div style={{ fontSize: 13, color: C.muted }}>Pourquoi : {p.rationale}</div>}
              <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
                <button onClick={() => decide(p.id, "accept")} disabled={busy === p.id} style={{ ...buttonBase, background: C.ok, color: "#fff" }}>
                  Accepter
                </button>
                <button onClick={() => decide(p.id, "reject")} disabled={busy === p.id} style={{ ...buttonBase, background: C.panel, color: C.ink, borderColor: C.line }}>
                  Rejeter
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section>
        <h2 style={{ fontSize: 18, margin: "0 0 8px" }}>Skills ({skills.length})</h2>
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {skills.map((s) => (
            <details key={s.name} style={card}>
              <summary style={{ cursor: "pointer" }}>
                <strong>{s.name}</strong> <span style={{ color: C.muted }}>v{s.version} · {s.description}</span>
              </summary>
              <pre style={{ whiteSpace: "pre-wrap", fontFamily: "inherit", fontSize: 14, lineHeight: 1.55, margin: "10px 0 0" }}>{s.body}</pre>
            </details>
          ))}
        </div>
      </section>

      <section>
        <h2 style={{ fontSize: 18, margin: "0 0 4px" }}>Résultats par version de skill</h2>
        <p style={{ margin: 0, color: C.muted, fontSize: 14 }}>
          {metrics?.total_tasks ?? 0} tâche(s) enregistrée(s). Une version de skill utile devrait faire baisser le nombre moyen de tentatives.
        </p>
        {metrics && <MetricsTable title="Par type de site" rows={metrics.by_kind} />}
        {metrics && <MetricsTable title="Par version de skill" rows={metrics.by_skill_version} />}
      </section>
    </div>
  );
}
