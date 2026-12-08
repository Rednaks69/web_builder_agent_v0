"use client"

import React, { useEffect, useState } from "react"
import GenerateTab from "../components/GenerateTab"
import SitesTab from "../components/SitesTab"
import SkillsTab from "../components/SkillsTab"
import { C } from "../lib/ui"

type Tab = "generate" | "sites" | "skills"
const TABS: { id: Tab; label: string }[] = [
  { id: "generate", label: "Générer" },
  { id: "sites", label: "Sites" },
  { id: "skills", label: "Skills" },
]
const KEY_STORAGE = "site-agent-key"

export default function Page() {
  const [tab, setTab] = useState<Tab>("generate")
  const [apiKey, setApiKey] = useState("")
  const [draft, setDraft] = useState("")

  // La clé reste dans sessionStorage : elle disparaît à la fermeture de l'onglet.
  useEffect(() => {
    try {
      setApiKey(sessionStorage.getItem(KEY_STORAGE) ?? "")
    } catch {
      /* stockage indisponible */
    }
  }, [])

  const saveKey = () => {
    const value = draft.trim()
    setApiKey(value)
    try {
      sessionStorage.setItem(KEY_STORAGE, value)
    } catch {
      /* stockage indisponible */
    }
  }

  return (
    <main
      style={{
        background: C.bg,
        minHeight: "100vh",
        color: C.ink,
        fontFamily: "system-ui, -apple-system, 'Segoe UI', sans-serif",
      }}
    >
      <style>{`
        button:focus-visible, textarea:focus-visible, input:focus-visible, select:focus-visible, summary:focus-visible, a:focus-visible { outline: 2px solid ${C.accent}; outline-offset: 2px; }
        button:disabled { opacity: .55; cursor: not-allowed !important; }
      `}</style>

      <div
        style={{ maxWidth: 960, margin: "0 auto", padding: "36px 20px 80px" }}
      >
        <h1
          style={{ fontSize: 26, margin: "0 0 4px", letterSpacing: "-0.01em" }}
        >
          Site Agent
        </h1>
        <p style={{ margin: "0 0 24px", color: C.muted, lineHeight: 1.5 }}>
          Décris un site : l&apos;agent l&apos;écrit, le teste dans un sandbox
          Docker, te le montre, puis le déploie derrière nginx une fois que tu
          l&apos;as validé.
        </p>

        {!apiKey ? (
          <section
            style={{
              background: C.panel,
              border: `1px solid ${C.line}`,
              borderRadius: 10,
              padding: 20,
            }}
          >
            <label
              htmlFor="key"
              style={{ display: "block", fontWeight: 600, marginBottom: 6 }}
            >
              Clé d&apos;API (variable API_KEY du fichier .env)
            </label>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <input
                id="key"
                type="password"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && saveKey()}
                autoComplete="off"
                style={{
                  flex: "1 1 300px",
                  padding: 10,
                  borderRadius: 6,
                  border: `1px solid ${C.line}`,
                  fontSize: 15,
                }}
              />
              <button
                onClick={saveKey}
                disabled={draft.trim().length < 16}
                style={{
                  padding: "10px 18px",
                  borderRadius: 6,
                  border: "none",
                  background: C.accent,
                  color: "#fff",
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                Continuer
              </button>
            </div>
          </section>
        ) : (
          <>
            <nav
              role="tablist"
              style={{
                display: "flex",
                gap: 6,
                marginBottom: 20,
                borderBottom: `1px solid ${C.line}`,
              }}
            >
              {TABS.map((t) => (
                <button
                  key={t.id}
                  role="tab"
                  aria-selected={tab === t.id}
                  onClick={() => setTab(t.id)}
                  style={{
                    padding: "10px 16px",
                    border: "none",
                    borderBottom: `3px solid ${tab === t.id ? C.accent : "transparent"}`,
                    background: "transparent",
                    color: tab === t.id ? C.ink : C.muted,
                    fontWeight: 600,
                    fontSize: 15,
                    cursor: "pointer",
                  }}
                >
                  {t.label}
                </button>
              ))}
              <button
                onClick={() => {
                  try {
                    sessionStorage.removeItem(KEY_STORAGE)
                  } catch {
                    /* ignore */
                  }
                  setApiKey("")
                  setDraft("")
                }}
                style={{
                  marginLeft: "auto",
                  padding: "10px 12px",
                  border: "none",
                  background: "transparent",
                  color: C.muted,
                  cursor: "pointer",
                  fontSize: 14,
                }}
              >
                Changer de clé
              </button>
            </nav>

            {/* Les onglets restent montés : changer d'onglet ne coupe pas le flux d'une tâche en cours. */}
            <div hidden={tab !== "generate"}>
              <GenerateTab apiKey={apiKey} />
            </div>
            <div hidden={tab !== "sites"}>
              {tab === "sites" && <SitesTab apiKey={apiKey} />}
            </div>
            <div hidden={tab !== "skills"}>
              {tab === "skills" && <SkillsTab apiKey={apiKey} />}
            </div>
          </>
        )}
      </div>
    </main>
  )
}
