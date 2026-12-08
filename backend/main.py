import asyncio
import json
import logging
import secrets
import uuid
from contextlib import asynccontextmanager
from typing import Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import config
import siteops
import skills
import workflow

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("site-agent")

TERMINAL_EVENTS = {"completed", "failed", "rejected"}
_background_tasks: set[asyncio.Task] = set()

if not config.API_KEY or len(config.API_KEY) < 16:
    # Le backend pilote Docker : sans clé d'API solide, n'importe qui pourrait déployer du code sur la machine.
    raise RuntimeError("API_KEY absente ou trop courte (16 caractères minimum). Définis-la dans le fichier .env.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    skills.ensure_seeded()
    await asyncio.to_thread(siteops.sweep_stale)
    yield


app = FastAPI(title="Site Agent", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
)


def require_key(x_api_key: str = Header(default="")) -> None:
    if not secrets.compare_digest(x_api_key.encode(), config.API_KEY.encode()):
        raise HTTPException(status_code=401, detail="Clé d'API invalide.")


class TaskRequest(BaseModel):
    prompt: str = Field(min_length=3, max_length=4000)
    kind: Literal["auto", "static", "nextjs", "fullstack"] = "auto"


class HumanDecision(BaseModel):
    approved: bool
    feedback: str = Field(default="", max_length=2000)
    abort: bool = False


async def authorize(task_id: str, token: str) -> None:
    expected = await workflow.redis_client.hget(f"task:{task_id}", "token")
    if not expected or not secrets.compare_digest(expected, token):
        raise HTTPException(status_code=403, detail="Jeton invalide ou tâche inconnue.")


# --- Tâches -----------------------------------------------------------------


@app.post("/api/tasks", dependencies=[Depends(require_key)])
async def start_task(req: TaskRequest):
    task_id = str(uuid.uuid4())
    token = secrets.token_urlsafe(24)
    await workflow.redis_client.hset(f"task:{task_id}", mapping={"token": token, "status": "queued"})
    await workflow.redis_client.expire(f"task:{task_id}", config.STREAM_TTL)

    task = asyncio.create_task(workflow.run_workflow_safely(task_id, req.prompt, req.kind))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return {"task_id": task_id, "token": token}


@app.get("/api/tasks/{task_id}/stream")
async def stream_task_events(task_id: str, request: Request, token: str = Query(...)):
    """SSE rejouable (Last-Event-ID). Le jeton de tâche remplace l'en-tête, qu'EventSource ne sait pas envoyer."""
    await authorize(task_id, token)
    key = f"events:{task_id}"
    last_id = request.headers.get("last-event-id") or "0-0"

    async def event_generator():
        cursor = last_id
        while True:
            if await request.is_disconnected():
                return
            result = await workflow.redis_client.xread({key: cursor}, block=15000, count=50)
            if not result:
                yield ": keepalive\n\n"
                continue
            for _, entries in result:
                for entry_id, fields in entries:
                    cursor = entry_id
                    yield f"id: {entry_id}\ndata: {fields['data']}\n\n"
                    if json.loads(fields["data"]).get("type") in TERMINAL_EVENTS:
                        return

    return StreamingResponse(
        event_generator(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/tasks/{task_id}/approve")
async def submit_human_decision(task_id: str, decision: HumanDecision, token: str = Query(...)):
    await authorize(task_id, token)
    status = await workflow.redis_client.hget(f"task:{task_id}", "status")
    if status != "awaiting_human":
        raise HTTPException(status_code=409, detail="Cette tâche n'attend pas de décision.")
    await workflow.redis_client.rpush(f"decision:{task_id}", decision.model_dump_json())
    await workflow.redis_client.expire(f"decision:{task_id}", config.STREAM_TTL)
    return {"status": "decision_recorded"}


# --- Sites déployés ----------------------------------------------------------


@app.get("/api/sites", dependencies=[Depends(require_key)])
async def get_sites():
    return await asyncio.to_thread(siteops.list_sites)


@app.delete("/api/sites/{slug}", dependencies=[Depends(require_key)])
async def delete_site(slug: str, purge_data: bool = True):
    try:
        await asyncio.to_thread(siteops.remove_site, slug, purge_data)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "removed"}


# --- Skills ------------------------------------------------------------------


@app.get("/api/skills", dependencies=[Depends(require_key)])
async def get_skills():
    return [s.to_dict() for s in skills.list_skills().values()]


@app.get("/api/skill-proposals", dependencies=[Depends(require_key)])
async def get_proposals(status: Optional[Literal["pending", "accepted", "rejected"]] = "pending"):
    return skills.list_proposals(status)


@app.post("/api/skill-proposals/{pid}/accept", dependencies=[Depends(require_key)])
async def accept_proposal(pid: str):
    try:
        return skills.accept_proposal(pid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/skill-proposals/{pid}/reject", dependencies=[Depends(require_key)])
async def reject_proposal(pid: str):
    try:
        return skills.reject_proposal(pid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/metrics", dependencies=[Depends(require_key)])
async def get_metrics():
    return skills.metrics_summary()


@app.get("/healthz")
async def healthz():
    await workflow.redis_client.ping()
    return {"status": "ok"}
