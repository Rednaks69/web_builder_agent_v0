---
name: common
description: Rules shared by every generated site (hosting constraints, quality, accessibility).
version: 1
---
# Common rules

- The site is served by nginx on its own subdomain: never use a base path (no basePath, no /site-name/ prefix in URLs).
- Use relative URLs (/api/..., style.css), never http://localhost:... or a container address.
- Binary images are not possible: use inline SVG, CSS gradients, or emoji.
- The site must be self-contained: no required external service, no CDN. Write the CSS yourself and use system fonts (font-family: system-ui, sans-serif).
- Write the site's text in the language of the user's request, with realistic content. Never use lorem ipsum.
- Use a responsive design (mobile first), sufficient contrast and semantic tags (header, main, nav, footer). A <title> and a <meta name="viewport"> are required.
- Do not write a Dockerfile, an nginx configuration or a docker-compose file: the infrastructure generates them.
- Every file must be complete. Never write placeholders such as "rest of the code here".

## Lessons learned
