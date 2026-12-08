"""Simule le workflow complet avec un faux LLM, un faux Docker et un Redis factice.
Prérequis : pip install fakeredis.  Lancement : cd backend && python tests/test_flow.py"""
import asyncio
import json
import os
import pathlib
import sys
import tempfile
import types

TMP = tempfile.mkdtemp()
os.environ.update(API_KEY="k" * 32, DATA_DIR=f"{TMP}/data", NGINX_SITES_DIR=f"{TMP}/data/nginx", HITL_TIMEOUT="20")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import fakeredis.aioredis as fr  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import agents, config, main, siteops, skills, workflow  # noqa: E402

workflow.redis_client = fr.FakeRedis(decode_responses=True)
skills.ensure_seeded()


class Chain:
    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), []

    async def ainvoke(self, variables):
        self.calls.append(variables)
        return types.SimpleNamespace(content=self.outputs.pop(0))


HTML = "<!doctype html><html><head><title>t</title></head><body>" + "x" * 80 + "</body></html>"


def files(html):
    return f'<summary>s</summary><file path="index.html">\n{html}\n</file>'


coder = Chain([
    "bla bla sans balises",                                   # 1. format invalide
    files("pas de balise html"),                              # 2. validation échoue
    files(HTML),                                              # 3. build échoue (simulé)
    files(HTML),                                              # 4. run échoue (simulé)
    files(HTML),                                              # 5. succès -> l'humain REJETTE
    files(HTML.replace("x" * 80, "y" * 80)),                  # 6. révision -> l'humain approuve
])
agents.coder_chain = coder
agents.planner_chain = Chain(["<kind>static</kind><name>Mon Blog</name><skills>common</skills><summary>Un blog</summary>"])
agents.curator_chain = Chain(['<skill_update skill="static-html" action="append"><rationale>r</rationale>'
                              '<content>Toujours inclure une balise html complète dans index.html.</content></skill_update>'])

calls = {"build": 0, "run": 0, "deploy": []}


def build(task, n, kind, f):
    calls["build"] += 1
    return (False, "Échec du build de l'image web :\nnpm ERR!") if calls["build"] == 1 else (True, "")


def run(task, n, kind):
    calls["run"] += 1
    return (False, "Aucune réponse valide") if calls["run"] == 1 else (True, "")


def deploy(task, n, kind, slug):
    calls["deploy"].append((n, slug))
    return True, "", f"http://{slug}.localhost:8080"


siteops.build_candidate = build
siteops.run_candidate = run
siteops.expose_preview = lambda t, n, k: (True, "", f"http://preview-{t[:8]}.localhost:8080")
siteops.cleanup_sandbox = lambda *a, **k: None
siteops.stop_sandbox = lambda *a, **k: None
siteops.unique_slug = lambda b: b
siteops.deploy_candidate = deploy


async def human(task_id):
    """Rejette le 1er candidat, approuve le 2e."""
    decisions = [{"approved": False, "feedback": "Plus de couleurs"}, {"approved": True, "feedback": ""}]
    while decisions:
        await asyncio.sleep(0.05)
        if await workflow.redis_client.hget(f"task:{task_id}", "status") == "awaiting_human":
            await workflow.redis_client.rpush(f"decision:{task_id}", json.dumps(decisions.pop(0)))
            await asyncio.sleep(0.3)


async def scenario():
    tid = "abcdef12-0000-0000-0000-000000000000"
    await workflow.redis_client.hset(f"task:{tid}", mapping={"token": "tok", "status": "queued"})
    await asyncio.gather(workflow.run_workflow_safely(tid, "Un blog simple", "auto"), human(tid))
    entries = await workflow.redis_client.xrange(f"events:{tid}")
    return [json.loads(f["data"]) for _, f in entries]


events = asyncio.run(scenario())
kinds = [e["type"] for e in events]
stages = [e["stage"] for e in events if e["type"] == "attempt_error"]
assert stages == ["format", "validation", "build", "run"], stages
assert kinds.count("hitl_required") == 2 and kinds[-1] == "completed", kinds
assert calls["deploy"] == [(6, "mon-blog")], calls["deploy"]  # déploie la tentative approuvée, sans rebuild
last = events[-1]
assert last["url"] == "http://mon-blog.localhost:8080" and last["skill_proposals"] == 1, last
plan = next(e for e in events if e["type"] == "plan")
assert plan["kind"] == "static" and plan["slug"] == "mon-blog" and set(plan["skills"]) == {"common", "static-html"}
assert coder.calls[0]["mode"] == "CRÉATION" and coder.calls[5]["mode"] == "RÉVISION" and "Plus de couleurs" in coder.calls[5]["feedback"]
assert "format" in coder.calls[1]["error"] and "index.html" in coder.calls[2]["error"] and "npm ERR" in coder.calls[3]["error"]
assert "Skill : common" in coder.calls[0]["skills"]
hitl = next(e for e in events if e["type"] == "hitl_required")
assert hitl["preview_url"].startswith("http://preview-abcdef12") and hitl["files"][0]["path"] == "index.html"
props = skills.list_proposals()
assert len(props) == 1 and props[0]["skill"] == "static-html"
assert skills.metrics_summary()["by_kind"]["static"]["success_rate"] == 1.0
print("WORKFLOW : OK")


# ---------- API ----------
async def noop(*a, **k):
    pass


main.workflow.run_workflow_safely = noop
c = TestClient(main.app)
H = {"x-api-key": "k" * 32}
assert c.get("/api/skills").status_code == 401 and c.get("/api/skills", headers={"x-api-key": "faux"}).status_code == 401
assert c.post("/api/tasks", json={"prompt": "un site"}).status_code == 401
assert len(c.get("/api/skills", headers=H).json()) == 4
r = c.post("/api/tasks", json={"prompt": "Un site de test", "kind": "static"}, headers=H)
assert r.status_code == 200
t = r.json()
assert c.post("/api/tasks", json={"prompt": "x"}, headers=H).status_code == 422
assert c.post("/api/tasks", json={"prompt": "Un site", "kind": "wordpress"}, headers=H).status_code == 422
assert c.post(f"/api/tasks/{t['task_id']}/approve?token=faux", json={"approved": True}).status_code == 403
assert c.post(f"/api/tasks/{t['task_id']}/approve?token={t['token']}", json={"approved": True}).status_code == 409
assert c.get(f"/api/tasks/{t['task_id']}/stream?token=faux").status_code == 403
pid = props[0]["id"]
assert c.post(f"/api/skill-proposals/{pid}/accept", headers=H).status_code == 200
assert c.post(f"/api/skill-proposals/{pid}/accept", headers=H).status_code == 400
assert next(s for s in c.get("/api/skills", headers=H).json() if s["name"] == "static-html")["version"] == 2
assert c.delete("/api/sites/AB", headers=H).status_code == 400
print("API : OK")
