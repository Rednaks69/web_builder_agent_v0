---
name: static-html
description: Static HTML, CSS and JavaScript site served by nginx (no build step).
version: 1
---
# Static site

- Files at the project root: index.html (required), then style.css and script.js if useful. Extra pages: about.html, contact.html, etc.
- In the HTML, reference files with simple paths: href="style.css", src="script.js", href="about.html".
- A single index.html with inline CSS and JS is enough for a simple site.
- No npm module, no bundler, no TypeScript: plain HTML, CSS and native JavaScript only.
- A form cannot send anything to a server (there is no backend): use it for the interface only, or offer a mailto: link.

## Lessons learned
