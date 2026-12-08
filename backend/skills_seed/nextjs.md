---
name: nextjs
description: Next.js 14 site (App Router, TypeScript) that builds and starts without errors in the container.
version: 1
---
# Next.js site

- App Router only: app/layout.tsx, app/page.tsx, app/globals.css (imported in layout.tsx). Extra pages: app/about/page.tsx.
- Write TypeScript (.tsx). Components that use useState, useEffect or onClick start with "use client" on the first line.
- Allowed dependencies: next, react, react-dom, typescript. Nothing else (no tailwind, axios, framer-motion, etc.). For styling, write CSS in globals.css or in CSS modules (*.module.css).
- Do not create package.json, next.config or tsconfig.json: the infrastructure generates them.
- Do not use next/font/google or remote images: the build has no reliable network. Use system fonts only.
- The "@/..." alias points to the project root (example: import Hero from "@/components/Hero").
- Export page components with export default. The "metadata" export is only for server components (never in a "use client" file).

## Lessons learned
