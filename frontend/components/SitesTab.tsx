"use client";

import React, { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../lib/api";
import { C, ErrorBanner, buttonBase, card } from "../lib/ui";

interface Site {
  slug: string;
  kind: string;
  url: string;
  status: string;
  containers: { name: string; status: string }[];
}

const KIND_LABEL: Record<string, string> = { static: "HTML statique", nextjs: "Next.js", fullstack: "Python + Next.js" };

export default function SitesTab({ apiKey }: { apiKey: string }) {
  const [sites, setSites] = useState<Site[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setSites(await api<Site[]>("/api/sites", apiKey));
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [apiKey]);

  useEffect(() => {
    void load();
  }, [load]);

  const remove = async (slug: string) => {
    if (!window.confirm(`Supprimer le site « ${slug} » (conteneurs, données et route nginx) ?`)) return;
    setBusy(slug);
    try {
      await api(`/api/sites/${slug}`, apiKey, { method: "DELETE" });
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
        <h2 style={{ fontSize: 18, margin: 0 }}>Sites déployés</h2>
        <button onClick={load} style={{ ...buttonBase, background: C.panel, color: C.ink, borderColor: C.line }}>
          Actualiser
        </button>
      </div>
      {error && <ErrorBanner message={error} />}
      {sites && sites.length === 0 && <p style={{ color: C.muted }}>Aucun site pour l&apos;instant.</p>}
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {(sites ?? []).map((s) => (
          <div key={s.slug} style={{ ...card, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <div>
              <a href={s.url} target="_blank" rel="noreferrer" style={{ color: C.accent, fontWeight: 600, fontSize: 16 }}>
                {s.slug}
              </a>
              <div style={{ color: C.muted, fontSize: 14, marginTop: 2 }}>
                {KIND_LABEL[s.kind] ?? s.kind} · {s.status} · {s.url}
              </div>
            </div>
            <button
              onClick={() => remove(s.slug)}
              disabled={busy === s.slug}
              style={{ ...buttonBase, background: C.panel, color: C.bad, borderColor: `${C.bad}66` }}
            >
              {busy === s.slug ? "Suppression…" : "Supprimer"}
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
