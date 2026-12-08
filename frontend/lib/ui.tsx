import React from "react";

export const C = {
  bg: "#f4f5f7",
  panel: "#ffffff",
  ink: "#15181e",
  muted: "#5b6472",
  line: "#dfe3e8",
  accent: "#2b59d9",
  ok: "#1b7f55",
  okBg: "#eaf6f0",
  bad: "#b3261e",
  badBg: "#fdf0ef",
  warn: "#9a5b00",
  warnBg: "#fff6e5",
  codeBg: "#10141b",
  codeInk: "#dbe2ee",
};

export const MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace";

export const buttonBase: React.CSSProperties = {
  padding: "10px 18px",
  borderRadius: 6,
  border: "1px solid transparent",
  fontWeight: 600,
  fontSize: 14,
  cursor: "pointer",
};

export const card: React.CSSProperties = {
  background: C.panel,
  border: `1px solid ${C.line}`,
  borderRadius: 10,
  padding: 16,
};

export function CodeBlock({ children, danger = false }: { children: string; danger?: boolean }) {
  return (
    <pre
      style={{
        margin: "8px 0 0",
        padding: 12,
        borderRadius: 6,
        overflowX: "auto",
        fontFamily: MONO,
        fontSize: 13,
        lineHeight: 1.5,
        background: danger ? C.badBg : C.codeBg,
        color: danger ? C.bad : C.codeInk,
        border: danger ? `1px solid ${C.bad}33` : "none",
        whiteSpace: "pre-wrap",
        wordBreak: "break-word",
        maxHeight: 360,
      }}
    >
      {children}
    </pre>
  );
}

export function ErrorBanner({ message }: { message: string }) {
  return (
    <div role="alert" style={{ background: C.badBg, color: C.bad, border: `1px solid ${C.bad}55`, borderRadius: 8, padding: 12, marginBottom: 16 }}>
      {message}
    </div>
  );
}
