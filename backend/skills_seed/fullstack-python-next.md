---
name: fullstack-python-next
description: Full site with a Python FastAPI backend (backend/ folder) and a Next.js frontend (frontend/ folder) behind the same domain name.
version: 1
---
# Full-stack Python + Next.js site

- All paths start with frontend/ (Next.js project, see the nextjs skill) or backend/ (Python API).
- backend/main.py contains `app = FastAPI()`. EVERY route starts with /api (example: @app.get("/api/items")).
- You must add GET /api/health returning {"status": "ok"}: the infrastructure uses it to check that the API starts.
- Allowed Python libraries: the standard library, fastapi, pydantic, jinja2, httpx, python-multipart. No SQLAlchemy or other ORM: use sqlite3.
- Persistence: write only under /data (example: sqlite3.connect("/data/app.db")). Create the tables at startup if they do not exist.
- backend/requirements.txt is generated: do not create it.
- The frontend calls the API with a relative URL: fetch("/api/items"). Never http://localhost:8000 or a container name.
- Make API calls in "use client" components (useEffect, event handlers), not in server components.
- No CORS to configure: the frontend and the API share the same origin.

## Lessons learned
