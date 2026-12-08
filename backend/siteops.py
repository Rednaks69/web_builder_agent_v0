"""Tout ce qui touche à Docker et nginx. Le modèle ne contrôle JAMAIS ces appels :
il fournit des fichiers texte, ce module les valide, les normalise puis construit et lance
les conteneurs avec des options fixes (pas de privilèges, pas de montage hôte, limites de ressources).
"""
import ast
import json
import logging
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

import docker
import httpx

import config

logger = logging.getLogger("siteops")

KINDS = ("static", "nextjs", "fullstack")

# Versions imposées par l'infrastructure : le modèle déclare des NOMS, jamais des versions
# (il invente des versions qui n'existent pas).
ALLOWED_NPM = {
    "next": "14.2.15",
    "react": "18.3.1",
    "react-dom": "18.3.1",
    "typescript": "^5",
    "@types/node": "^20",
    "@types/react": "^18",
    "@types/react-dom": "^18",
}
ALLOWED_PIP = {
    "fastapi": "fastapi==0.115.0",
    "uvicorn": "uvicorn[standard]==0.30.6",
    "pydantic": "pydantic==2.9.2",
    "jinja2": "jinja2>=3.1,<4",
    "httpx": "httpx>=0.27,<0.28",
    "python-multipart": "python-multipart>=0.0.9",
}
PY_IMPORT_ALLOWED = {"fastapi", "starlette", "pydantic", "uvicorn", "jinja2", "httpx", "multipart", "typing_extensions", "anyio"}
NODE_BUILTINS = {"fs", "path", "crypto", "os", "util", "url", "stream", "buffer", "events", "http", "https", "zlib", "querystring"}

TEXT_EXT = {".html", ".htm", ".css", ".js", ".mjs", ".cjs", ".json", ".ts", ".tsx", ".jsx", ".md", ".txt", ".svg", ".py", ".xml", ".webmanifest"}
RESERVED_NAMES = {"docker-compose.yml", "docker-compose.yaml", ".dockerignore", "nginx.conf", ".env"}

NEXT_CONFIG = (
    "module.exports = {\n"
    "  reactStrictMode: true,\n"
    "  eslint: { ignoreDuringBuilds: true },\n"
    "  typescript: { ignoreBuildErrors: true },\n"
    "};\n"
)
LAYOUT_TSX = (
    'import "./globals.css";\n\n'
    "export default function RootLayout({ children }: { children: React.ReactNode }) {\n"
    '  return (\n    <html lang="fr">\n      <body>{children}</body>\n    </html>\n  );\n}\n'
)
LAYOUT_JSX = (
    'import "./globals.css";\n\n'
    "export default function RootLayout({ children }) {\n"
    '  return (\n    <html lang="fr">\n      <body>{children}</body>\n    </html>\n  );\n}\n'
)
TSCONFIG = {
    "compilerOptions": {
        "target": "es2017", "lib": ["dom", "dom.iterable", "esnext"], "allowJs": True, "skipLibCheck": True,
        "strict": False, "noEmit": True, "esModuleInterop": True, "module": "esnext", "moduleResolution": "bundler",
        "resolveJsonModule": True, "isolatedModules": True, "jsx": "preserve", "incremental": True,
        "plugins": [{"name": "next"}], "paths": {"@/*": ["./*"]},
    },
    "include": ["next-env.d.ts", "**/*.ts", "**/*.tsx", ".next/types/**/*.ts"],
    "exclude": ["node_modules"],
}

DOCKERFILE_STATIC = """FROM nginxinc/nginx-unprivileged:alpine
COPY src/ /usr/share/nginx/html/
EXPOSE 8080
"""

DOCKERFILE_NEXT = """FROM node:20-alpine
RUN mkdir -p /app && chown node:node /app
WORKDIR /app
USER node
COPY --chown=node:node package*.json ./
RUN npm install --ignore-scripts --no-audit --no-fund
COPY --chown=node:node . .
RUN npm run build
ENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0 NEXT_TELEMETRY_DISABLED=1
EXPOSE 3000
CMD ["npm", "start"]
"""

DOCKERFILE_API = """FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd -m app && mkdir -p /data && chown app:app /data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
USER app
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
"""


# =========================================================================
# 1. Validation et normalisation (pur Python : testable sans Docker)
# =========================================================================


def safe_path(raw: str) -> Optional[str]:
    p = raw.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or p.startswith("/") or "\x00" in p:
        return None
    parts = PurePosixPath(p).parts
    if any(part in ("..", "") for part in parts):
        return None
    return str(PurePosixPath(*parts))


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:30].strip("-")
    if len(slug) < 3:
        slug = f"site-{slug}".strip("-")
    return slug or "site"


def _import_roots(content: str) -> set[str]:
    """Paquets npm importés (hors imports relatifs, alias @/ et modules Node)."""
    specs = set(re.findall(r"""from\s*['"]([^'"]+)['"]""", content))
    specs |= set(re.findall(r"""import\s*['"]([^'"]+)['"]""", content))
    specs |= set(re.findall(r"""(?:require|import)\(\s*['"]([^'"]+)['"]\s*\)""", content))
    roots = set()
    for spec in specs:
        if spec.startswith((".", "@/", "~/", "node:")):
            continue
        parts = spec.split("/")
        root = "/".join(parts[:2]) if spec.startswith("@") else parts[0]
        if root not in NODE_BUILTINS:
            roots.add(root)
    return roots


def _normalize_next(files: dict[str, str], prefix: str) -> tuple[dict[str, str], list[str], list[str]]:
    errors: list[str] = []
    fixes: list[str] = []
    files = dict(files)

    for name in ("next.config.js", "next.config.mjs", "next.config.ts", "next.config.cjs"):
        if name in files:
            del files[name]
            fixes.append(f"{prefix}{name} retiré : la configuration Next.js est imposée par l'infrastructure.")
    files["next.config.js"] = NEXT_CONFIG

    has_app = any(re.fullmatch(r"(src/)?app/page\.(tsx|jsx|js|ts)", p) for p in files)
    has_pages = any(re.fullmatch(r"(src/)?pages/index\.(tsx|jsx|js|ts)", p) for p in files)
    if not (has_app or has_pages):
        errors.append(f"{prefix}app/page.tsx est requis (App Router).")

    uses_ts = any(p.endswith((".ts", ".tsx")) for p in files)
    if has_app:
        base = "src/app" if any(p.startswith("src/app/") for p in files) else "app"
        if not any(re.fullmatch(rf"{base}/layout\.(tsx|jsx|js|ts)", p) for p in files):
            layout = f"{base}/layout." + ("tsx" if uses_ts else "jsx")
            files[layout] = LAYOUT_TSX if uses_ts else LAYOUT_JSX
            fixes.append(f"{prefix}{layout} généré (manquant).")
            css = f"{base}/globals.css"
            if css not in files:
                files[css] = "body { margin: 0; font-family: system-ui, sans-serif; }\n"
                fixes.append(f"{prefix}{css} généré (importé par le layout).")

    if uses_ts and "tsconfig.json" not in files:
        tsconfig = json.loads(json.dumps(TSCONFIG))
        if any(p.startswith("src/") for p in files):
            tsconfig["compilerOptions"]["paths"] = {"@/*": ["./src/*"]}
        files["tsconfig.json"] = json.dumps(tsconfig, indent=2) + "\n"
        fixes.append(f"{prefix}tsconfig.json généré.")

    declared: dict = {}
    if "package.json" in files:
        try:
            pkg = json.loads(files["package.json"])
            for section in ("dependencies", "devDependencies"):
                value = pkg.get(section, {})
                if isinstance(value, dict):
                    declared.update(value)
        except (json.JSONDecodeError, AttributeError) as e:
            errors.append(f"{prefix}package.json invalide : {e}. Ne le crée pas, il est généré.")
    unknown = sorted(set(declared) - set(ALLOWED_NPM))
    if unknown:
        errors.append(f"{prefix}package.json : dépendances non autorisées {unknown}. Autorisées : {sorted(ALLOWED_NPM)}.")

    for path, content in files.items():
        if path.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs")):
            bad = sorted(r for r in _import_roots(content) if r not in ALLOWED_NPM)
            if bad:
                errors.append(f"{prefix}{path} : import de paquets non disponibles {bad}. Autorisés : {sorted(ALLOWED_NPM)}.")

    deps = {k: ALLOWED_NPM[k] for k in ("next", "react", "react-dom")}
    if uses_ts:
        for k in ("typescript", "@types/node", "@types/react", "@types/react-dom"):
            deps[k] = ALLOWED_NPM[k]
    files["package.json"] = json.dumps(
        {
            "name": "site", "version": "1.0.0", "private": True,
            "scripts": {"dev": "next dev", "build": "next build", "start": "next start"},
            "dependencies": deps,
        },
        indent=2,
    ) + "\n"
    return files, errors, fixes


def _normalize_api(files: dict[str, str]) -> tuple[dict[str, str], list[str], list[str]]:
    errors: list[str] = []
    fixes: list[str] = []
    files = dict(files)

    main = files.get("main.py")
    if main is None:
        errors.append("backend/main.py est requis (il contient `app = FastAPI()`).")
    elif not re.search(r"^\s*app\s*=\s*FastAPI\(", main, re.M):
        errors.append("backend/main.py doit contenir `app = FastAPI(...)`.")

    local = {PurePosixPath(p).parts[0].removesuffix(".py") for p in files if p.endswith(".py")}
    py_text = ""
    seen: set[str] = set()
    for path, content in files.items():
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(content)
        except SyntaxError as e:
            errors.append(f"backend/{path} ligne {e.lineno} : erreur de syntaxe Python ({e.msg}).")
            continue
        py_text += content + "\n"
        for node in ast.walk(tree):
            mods: list[str] = []
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module]
            for mod in mods:
                root = mod.split(".")[0]
                if root in sys.stdlib_module_names or root in PY_IMPORT_ALLOWED or root in local or root in seen:
                    continue
                seen.add(root)
                errors.append(
                    f"backend/{path} : le module `{root}` n'est pas disponible. "
                    f"Autorisés : bibliothèque standard + {sorted(ALLOWED_PIP)}."
                )

    if py_text and "/api/health" not in py_text:
        errors.append('backend : ajoute GET /api/health qui renvoie {"status": "ok"}.')
    for path, content in files.items():
        if not path.endswith(".py") or 'prefix="/api"' in content or "prefix='/api'" in content:
            continue
        for route in re.findall(r"""@\w+\.(?:get|post|put|delete|patch)\(\s*['"]([^'"]*)['"]""", content):
            if not route.startswith("/api"):
                errors.append(f"backend/{path} : la route {route!r} doit commencer par /api.")

    requested: set[str] = set()
    for line in files.get("requirements.txt", "").splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)", line.split("#")[0].strip())
        if m:
            requested.add(m.group(1).lower().replace("_", "-"))
    unknown = sorted(requested - set(ALLOWED_PIP))
    if unknown:
        errors.append(f"backend/requirements.txt : paquets non autorisés {unknown}. Autorisés : {sorted(ALLOWED_PIP)}. Ne crée pas ce fichier, il est généré.")
    needed = {"fastapi", "uvicorn"} | (requested & set(ALLOWED_PIP))
    if "Form(" in py_text or "UploadFile" in py_text:
        needed.add("python-multipart")
    if re.search(r"\bjinja2\b", py_text, re.I):
        needed.add("jinja2")
    if re.search(r"\bhttpx\b", py_text):
        needed.add("httpx")
    files["requirements.txt"] = "\n".join(ALLOWED_PIP[n] for n in sorted(needed)) + "\n"
    return files, errors, fixes


def normalize_project(kind: str, files: dict[str, str]) -> tuple[dict[str, str], list[str], list[str]]:
    """Retourne (fichiers normalisés, erreurs bloquantes, corrections automatiques)."""
    errors: list[str] = []
    fixes: list[str] = []
    out: dict[str, str] = {}

    if kind not in KINDS:
        return {}, [f"Type de site inconnu : {kind!r}."], []
    if len(files) > config.MAX_FILES:
        errors.append(f"Trop de fichiers ({len(files)}), maximum {config.MAX_FILES}.")

    total = 0
    for raw, content in files.items():
        path = safe_path(raw)
        if not path:
            errors.append(f"Chemin invalide : {raw!r} (relatif, sans .. ni slash initial).")
            continue
        name = PurePosixPath(path).name.lower()
        if name in RESERVED_NAMES or name.startswith("dockerfile"):
            errors.append(f"Fichier réservé à l'infrastructure : {path}. Ne le crée pas.")
            continue
        if PurePosixPath(path).suffix.lower() not in TEXT_EXT:
            errors.append(f"Extension non supportée : {path} (fichiers texte uniquement, pas d'image binaire : utilise du SVG).")
            continue
        if len(content) > config.MAX_FILE_CHARS:
            errors.append(f"{path} est trop long ({len(content)} caractères, maximum {config.MAX_FILE_CHARS}).")
            continue
        total += len(content)
        out[path] = content
    if total > config.MAX_TOTAL_CHARS:
        errors.append("Le projet dépasse la taille totale autorisée.")

    if kind == "static":
        if "index.html" not in out:
            errors.append("index.html est requis à la racine.")
        elif "<html" not in out["index.html"].lower():
            errors.append("index.html doit être un document HTML complet (balise <html>).")
        return out, errors, fixes

    if kind == "nextjs":
        return _finish(*_normalize_next(out, ""), errors, fixes)

    stray = [p for p in out if not p.startswith(("frontend/", "backend/"))]
    for p in stray:
        errors.append(f"{p} : en mode fullstack, tous les chemins commencent par frontend/ ou backend/.")
    web = {p[len("frontend/"):]: c for p, c in out.items() if p.startswith("frontend/")}
    api = {p[len("backend/"):]: c for p, c in out.items() if p.startswith("backend/")}
    web, e1, f1 = _normalize_next(web, "frontend/")
    api, e2, f2 = _normalize_api(api)
    for p, c in web.items():
        if re.search(r"localhost:\d+|https?://api\b|127\.0\.0\.1", c):
            errors.append(f"frontend/{p} : utilise des URLs relatives (fetch('/api/...')), jamais localhost ni le nom d'un conteneur.")
    merged = {f"frontend/{p}": c for p, c in web.items()} | {f"backend/{p}": c for p, c in api.items()}
    return merged, errors + e1 + e2, fixes + f1 + f2


def _finish(files, errs, fixes, prev_errors, prev_fixes):
    return files, prev_errors + errs, prev_fixes + fixes


# =========================================================================
# 2. Docker : écriture du projet, build, sandbox, sondes
# =========================================================================

_client: Optional[docker.DockerClient] = None


def client() -> docker.DockerClient:
    global _client
    if _client is None:
        # timeout HTTP long : un `npm install` silencieux pendant 60 s ne doit pas interrompre le build
        _client = docker.from_env(timeout=config.BUILD_TIMEOUT)
    return _client


def roles_for(kind: str) -> list[tuple[str, int]]:
    return {
        "static": [("web", 8080)],
        "nextjs": [("web", 3000)],
        "fullstack": [("web", 3000), ("api", 8000)],
    }[kind]


def _sbx_name(task_id: str, attempt: int, role: str) -> str:
    return f"sbx-{task_id[:8]}-{attempt}-{role}"


def _site_name(slug: str, role: str) -> str:
    return f"site-{slug}-{role}"


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for path, content in files.items():
        dest = (root / path).resolve()
        if not dest.is_relative_to(root.resolve()):
            raise ValueError(f"Chemin hors du projet : {path}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")


def write_project(work: Path, kind: str, files: dict[str, str]) -> dict[str, Path]:
    """Écrit les sources et le Dockerfile de chaque rôle. Retourne {rôle: dossier de build}."""
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    if kind == "static":
        _write_tree(work / "src", files)
        (work / "Dockerfile").write_text(DOCKERFILE_STATIC)
        return {"web": work}
    if kind == "nextjs":
        _write_tree(work / "web", files)
        (work / "web" / "Dockerfile").write_text(DOCKERFILE_NEXT)
        return {"web": work / "web"}
    web = {p[len("frontend/"):]: c for p, c in files.items() if p.startswith("frontend/")}
    api = {p[len("backend/"):]: c for p, c in files.items() if p.startswith("backend/")}
    _write_tree(work / "web", web)
    _write_tree(work / "api", api)
    (work / "web" / "Dockerfile").write_text(DOCKERFILE_NEXT)
    (work / "api" / "Dockerfile").write_text(DOCKERFILE_API)
    return {"web": work / "web", "api": work / "api"}


def _tail(text: str, limit: int = 3500) -> str:
    return text if len(text) <= limit else "[...]\n" + text[-limit:]


def _logs(container, tail: int = 60) -> str:
    try:
        return _tail(container.logs(tail=tail).decode("utf-8", errors="replace"), 2500)
    except Exception:
        return "(logs indisponibles)"


def build_candidate(task_id: str, attempt: int, kind: str, files: dict[str, str]) -> tuple[bool, str]:
    """Écrit le projet et construit les images. Retourne (ok, journal d'erreur)."""
    work = config.WORK_DIR / task_id / str(attempt)
    try:
        contexts = write_project(work, kind, files)
    except Exception as e:
        return False, f"Écriture du projet impossible : {e}"
    for role, context in contexts.items():
        tag = f"{_sbx_name(task_id, attempt, role)}:latest"
        try:
            client().images.build(
                path=str(context), tag=tag, rm=True, forcerm=True,
                labels={"site-agent.managed": "true", "site-agent.task": task_id},
            )
        except docker.errors.BuildError as e:
            lines = []
            for entry in e.build_log:
                if isinstance(entry, dict):
                    lines.append(str(entry.get("stream") or entry.get("error") or "").rstrip())
            return False, f"Échec du build de l'image {role} :\n{_tail(chr(10).join(l for l in lines if l))}"
        except Exception as e:
            return False, f"Erreur Docker pendant le build ({role}) : {e}"
    return True, ""


def _run(image: str, name: str, network: str, labels: dict, env: Optional[dict] = None,
         volumes: Optional[dict] = None, tmpfs: Optional[dict] = None, restart: bool = False):
    return client().containers.run(
        image, name=name, detach=True, network=network, labels=labels, environment=env or {},
        mem_limit=config.CONTAINER_MEM, memswap_limit=config.CONTAINER_MEM,
        nano_cpus=int(config.CONTAINER_CPUS * 1e9), pids_limit=config.CONTAINER_PIDS,
        cap_drop=["ALL"], security_opt=["no-new-privileges"],
        volumes=volumes, tmpfs=tmpfs,
        restart_policy={"Name": "unless-stopped"} if restart else None,
    )


def _html_ok(resp: httpx.Response) -> tuple[bool, str]:
    if resp.status_code != 200:
        return False, f"HTTP {resp.status_code}"
    body = resp.text
    if "<html" not in body.lower() or len(body) < 100:
        return False, "la réponse n'est pas une page HTML complète"
    if re.search(r"Internal Server Error|Application error|This page could not be found", body):
        return False, "la page affiche une erreur applicative"
    return True, ""


def _health_ok(resp: httpx.Response) -> tuple[bool, str]:
    return (resp.status_code == 200, f"HTTP {resp.status_code}")


def _wait_http(url: str, containers: list, timeout: int, check: Callable, headers: Optional[dict] = None) -> tuple[bool, str]:
    deadline = time.time() + timeout
    last = "aucune réponse"
    while time.time() < deadline:
        for c in containers:
            try:
                c.reload()
            except Exception:
                pass
            if c.status in ("exited", "dead"):
                code = c.attrs.get("State", {}).get("ExitCode")
                return False, f"Le conteneur {c.name} s'est arrêté (code {code}).\nLogs :\n{_logs(c)}"
        try:
            ok, why = check(httpx.get(url, timeout=5.0, follow_redirects=True, headers=headers))
            if ok:
                return True, ""
            last = why
        except httpx.HTTPError as e:
            last = f"{type(e).__name__}: {e}"
        time.sleep(1.0)
    logs = "\n".join(f"[{c.name}]\n{_logs(c)}" for c in containers)
    return False, f"Aucune réponse valide sur {url} après {timeout}s ({last}).\nLogs :\n{logs}"


def _probe(kind: str, names: dict[str, str], containers: list) -> tuple[bool, str]:
    ports = dict(roles_for(kind))
    ok, log = _wait_http(f"http://{names['web']}:{ports['web']}/", containers, config.PROBE_TIMEOUT, _html_ok)
    if not ok:
        return False, f"La page d'accueil ne répond pas correctement.\n{log}"
    if kind == "fullstack":
        ok, log = _wait_http(f"http://{names['api']}:{ports['api']}/api/health", containers, config.PROBE_TIMEOUT, _health_ok)
        if not ok:
            return False, f"GET /api/health ne répond pas correctement.\n{log}"
    return True, ""


def _probe_via_edge(kind: str, host: str, containers: list) -> tuple[bool, str]:
    headers = {"Host": host}
    base = f"http://{config.EDGE_HOST}"
    ok, log = _wait_http(f"{base}/", containers, config.PROBE_TIMEOUT, _html_ok, headers)
    if not ok:
        return False, f"La page d'accueil ne répond pas correctement via nginx.\n{log}"
    if kind == "fullstack":
        ok, log = _wait_http(f"{base}/api/health", containers, config.PROBE_TIMEOUT, _health_ok, headers)
        if not ok:
            return False, f"GET /api/health ne répond pas correctement via nginx.\n{log}"
    return True, ""


def run_candidate(task_id: str, attempt: int, kind: str) -> tuple[bool, str]:
    """Lance le candidat dans le réseau interne (sans accès internet) et vérifie qu'il répond."""
    containers = []
    names = {role: _sbx_name(task_id, attempt, role) for role, _ in roles_for(kind)}
    labels = {"site-agent.managed": "true", "site-agent.kind": "sandbox", "site-agent.task": task_id}
    try:
        for role, _ in roles_for(kind):
            tmpfs = {"/data": "size=64m,mode=1777", "/tmp": "size=64m"} if role == "api" else {"/tmp": "size=64m"}
            containers.append(_run(f"{names[role]}:latest", names[role], config.SANDBOX_NETWORK, labels, tmpfs=tmpfs))
    except Exception as e:
        return False, f"Lancement du conteneur impossible : {e}"
    return _probe(kind, names, containers)


# =========================================================================
# 3. nginx (edge) : une conf par site, validée puis rechargée
# =========================================================================


def render_conf(host: str, web: str, api: Optional[str] = None) -> str:
    proxy = (
        "    proxy_http_version 1.1;\n"
        "    proxy_set_header Host $host;\n"
        "    proxy_set_header X-Real-IP $remote_addr;\n"
        "    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n"
        "    proxy_set_header Upgrade $http_upgrade;\n"
        "    proxy_set_header Connection $connection_upgrade;\n"
    )
    api_block = f"  location /api/ {{\n    set $api http://{api};\n    proxy_pass $api;\n{proxy}  }}\n" if api else ""
    return (
        f"server {{\n  listen 80;\n  server_name {host};\n  client_max_body_size 10m;\n"
        f"  resolver 127.0.0.11 valid=10s ipv6=off;\n"
        f"{api_block}"
        f"  location / {{\n    set $web http://{web};\n    proxy_pass $web;\n{proxy}  }}\n}}\n"
    )


def _find_edge():
    found = client().containers.list(filters={"label": config.EDGE_LABEL})
    if not found:
        raise RuntimeError("Conteneur nginx edge introuvable (label site-agent.role=edge).")
    return found[0]


def apply_conf(name: str, content: str) -> tuple[bool, str]:
    config.NGINX_SITES_DIR.mkdir(parents=True, exist_ok=True)
    path = config.NGINX_SITES_DIR / f"{name}.conf"
    path.write_text(content, encoding="utf-8")
    try:
        edge = _find_edge()
        code, out = edge.exec_run(["nginx", "-t"])
        if code != 0:
            path.unlink(missing_ok=True)
            return False, f"Configuration nginx invalide :\n{_tail(out.decode(errors='replace'), 1500)}"
        code, out = edge.exec_run(["nginx", "-s", "reload"])
        if code != 0:
            path.unlink(missing_ok=True)
            return False, f"Rechargement nginx impossible :\n{_tail(out.decode(errors='replace'), 1500)}"
    except Exception as e:
        path.unlink(missing_ok=True)
        return False, f"Erreur nginx : {e}"
    return True, ""


def remove_conf(name: str) -> None:
    path = config.NGINX_SITES_DIR / f"{name}.conf"
    if not path.exists():
        return
    path.unlink(missing_ok=True)
    try:
        _find_edge().exec_run(["nginx", "-s", "reload"])
    except Exception:
        logger.warning("Rechargement nginx impossible après suppression de %s", name)


def _url(host: str) -> str:
    return f"http://{host}:{config.EDGE_PORT}"


def expose_preview(task_id: str, attempt: int, kind: str) -> tuple[bool, str, str]:
    """Route preview-<tâche>.<domaine> vers le candidat pour que l'humain le voie dans son navigateur."""
    task8 = task_id[:8]
    ports = dict(roles_for(kind))
    web = f"{_sbx_name(task_id, attempt, 'web')}:{ports['web']}"
    api = f"{_sbx_name(task_id, attempt, 'api')}:{ports['api']}" if kind == "fullstack" else None
    host = f"preview-{task8}.{config.BASE_DOMAIN}"
    ok, log = apply_conf(f"preview-{task8}", render_conf(host, web, api))
    return ok, log, _url(host)


# =========================================================================
# 4. Nettoyage, déploiement, gestion des sites
# =========================================================================


def cleanup_sandbox(task_id: str, attempt: Optional[int] = None) -> None:
    """Supprime conteneurs, images et route de preview d'un candidat (ou de toute la tâche)."""
    prefix = f"sbx-{task_id[:8]}-" + (f"{attempt}-" if attempt is not None else "")
    try:
        for c in client().containers.list(all=True, filters={"label": f"site-agent.task={task_id}"}):
            if c.name.startswith(prefix):
                c.remove(force=True)
        for image in client().images.list():
            for tag in image.tags:
                if tag.startswith(prefix):
                    try:
                        client().images.remove(tag, force=False)
                    except Exception:
                        pass
    except Exception:
        logger.exception("Nettoyage sandbox incomplet (%s)", prefix)
    if attempt is None:
        remove_conf(f"preview-{task_id[:8]}")
        shutil.rmtree(config.WORK_DIR / task_id, ignore_errors=True)


def stop_sandbox(task_id: str) -> None:
    """Supprime conteneurs et route d'aperçu, mais GARDE les images (elles serviront au déploiement)."""
    try:
        for c in client().containers.list(all=True, filters={"label": f"site-agent.task={task_id}"}):
            c.remove(force=True)
    except Exception:
        logger.exception("Arrêt du sandbox incomplet (%s)", task_id)
    remove_conf(f"preview-{task_id[:8]}")


def sweep_stale() -> None:
    """Au démarrage : supprime les sandbox et routes de preview orphelins d'un run précédent."""
    try:
        for c in client().containers.list(all=True, filters={"label": "site-agent.kind=sandbox"}):
            c.remove(force=True)
        if config.NGINX_SITES_DIR.exists():
            for conf in config.NGINX_SITES_DIR.glob("preview-*.conf"):
                conf.unlink(missing_ok=True)
    except Exception:
        logger.warning("Nettoyage au démarrage impossible (Docker indisponible ?)")


def _existing_slugs() -> set[str]:
    slugs = {c.labels.get("site-agent.slug", "") for c in client().containers.list(all=True, filters={"label": "site-agent.kind=site"})}
    if config.NGINX_SITES_DIR.exists():
        slugs |= {p.stem for p in config.NGINX_SITES_DIR.glob("*.conf")}
    return slugs


def unique_slug(base: str) -> str:
    taken = _existing_slugs()
    slug, n = base, 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    return slug


def deploy_candidate(task_id: str, attempt: int, kind: str, slug: str) -> tuple[bool, str, str]:
    """Retague les images validées, lance les conteneurs définitifs et branche nginx."""
    roles = roles_for(kind)
    names = {role: _site_name(slug, role) for role, _ in roles}
    labels = {
        "site-agent.managed": "true", "site-agent.kind": "site",
        "site-agent.slug": slug, "site-agent.site_kind": kind,
    }
    started: list = []
    try:
        for role, _ in roles:
            client().images.get(f"{_sbx_name(task_id, attempt, role)}:latest").tag(f"site-{slug}-{role}", tag="latest")
        for role, _ in roles:
            volumes = {f"site-{slug}-data": {"bind": "/data", "mode": "rw"}} if role == "api" else None
            started.append(_run(f"site-{slug}-{role}:latest", names[role], config.SITES_NETWORK,
                                {**labels, "site-agent.role": role}, volumes=volumes,
                                tmpfs={"/tmp": "size=64m"}, restart=True))
        ports = dict(roles_for(kind))
        web = f"{names['web']}:{ports['web']}"
        api = f"{names['api']}:{ports['api']}" if kind == "fullstack" else None
        host = f"{slug}.{config.BASE_DOMAIN}"
        ok, log = apply_conf(slug, render_conf(host, web, api))
        if not ok:
            raise RuntimeError(log)
        # Le backend n'est PAS sur le réseau des sites : on vérifie le site tel que le verra le visiteur, via l'edge.
        ok, log = _probe_via_edge(kind, host, started)
        if not ok:
            remove_conf(slug)
            raise RuntimeError(log)
        return True, "", _url(host)
    except Exception as e:
        for c in started:
            try:
                c.remove(force=True)
            except Exception:
                pass
        return False, f"Déploiement échoué : {e}", ""


def list_sites() -> list[dict]:
    groups: dict[str, dict] = {}
    for c in client().containers.list(all=True, filters={"label": "site-agent.kind=site"}):
        slug = c.labels.get("site-agent.slug", "?")
        site = groups.setdefault(slug, {
            "slug": slug, "kind": c.labels.get("site-agent.site_kind", "?"),
            "url": _url(f"{slug}.{config.BASE_DOMAIN}"), "containers": [], "created": c.attrs.get("Created", ""),
        })
        site["containers"].append({"name": c.name, "status": c.status})
    for site in groups.values():
        statuses = {x["status"] for x in site["containers"]}
        site["status"] = "running" if statuses == {"running"} else ",".join(sorted(statuses))
    return sorted(groups.values(), key=lambda s: s["created"], reverse=True)


def remove_site(slug: str, purge_data: bool = True) -> None:
    if not re.fullmatch(r"[a-z0-9-]{3,40}", slug):
        raise ValueError("Slug invalide.")
    containers = client().containers.list(all=True, filters={"label": [f"site-agent.slug={slug}", "site-agent.kind=site"]})
    if not containers:
        raise LookupError("Site introuvable.")
    for c in containers:
        c.remove(force=True)
    for role in ("web", "api"):
        try:
            client().images.remove(f"site-{slug}-{role}:latest", force=True)
        except Exception:
            pass
    if purge_data:
        try:
            client().volumes.get(f"site-{slug}-data").remove(force=True)
        except Exception:
            pass
    remove_conf(slug)
