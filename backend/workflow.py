"""Orchestration d'une tâche. Les « outils » (build, sandbox, sonde, nginx, déploiement) sont appelés par
CE code, jamais choisis librement par le modèle : un modèle local appelle mal les outils, et le harnais
doit rester déterministe. Chaque appel d'outil est publié comme événement `tool_call` dans l'interface.
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

import redis.asyncio as aioredis

import agents
import config
import siteops
import skills

logger = logging.getLogger("workflow")

redis_client = aioredis.from_url(config.REDIS_URL, decode_responses=True)
_slots = asyncio.Semaphore(config.TASK_CONCURRENCY)

Emit = Callable[..., Awaitable[None]]


# --- Événements (Redis Streams) --------------------------------------------


def make_emitter(task_id: str) -> Emit:
    key = f"events:{task_id}"

    async def emit(event_type: str, data: Optional[dict] = None) -> None:
        payload = json.dumps({"type": event_type, **(data or {})}, ensure_ascii=False)
        await redis_client.xadd(key, {"data": payload}, maxlen=2000, approximate=True)
        await redis_client.expire(key, config.STREAM_TTL)

    return emit


async def set_status(task_id: str, status: str) -> None:
    await redis_client.hset(f"task:{task_id}", "status", status)


# --- Contexte d'une tâche --------------------------------------------------


@dataclass
class Ctx:
    task_id: str
    request: str
    plan: agents.Plan
    emit: Emit
    skills_text: str
    skill_versions: dict
    files: dict = field(default_factory=dict)
    attempt_no: int = 0
    history: list = field(default_factory=list)
    feedback_log: list = field(default_factory=list)


@dataclass
class Candidate:
    attempt: int
    preview_url: str


async def _llm(chain, variables: dict) -> str:
    reply = await asyncio.wait_for(chain.ainvoke(variables), timeout=config.LLM_TIMEOUT)
    return reply.content


async def _blocking(fn, *args, timeout: Optional[int] = None):
    return await asyncio.wait_for(asyncio.to_thread(fn, *args), timeout=timeout or config.BUILD_TIMEOUT + 60)


# --- Boucle d'auto-correction ----------------------------------------------


async def build_loop(ctx: Ctx, feedback: str) -> Optional[Candidate]:
    """Génère, valide, construit et lance le site dans le sandbox, jusqu'à MAX_ATTEMPTS fois."""
    error = ""
    for _ in range(config.MAX_ATTEMPTS):
        ctx.attempt_no += 1
        n = ctx.attempt_no
        await ctx.emit("agent_step", {
            "agent": "CoderAgent", "attempt": n,
            "message": f"Génération des fichiers (tentative {n})...",
        })

        async def fail(stage: str, detail: str, summary: str = "") -> str:
            ctx.history.append({"attempt": n, "stage": stage, "error": detail, "summary": summary})
            await ctx.emit("attempt_error", {"attempt": n, "stage": stage, "error": detail})
            return f"Étape en échec : {stage}\n{detail}"

        # 1. Le Coder écrit (ou corrige) les fichiers
        try:
            text = await _llm(agents.coder_chain, {
                "kind": ctx.plan.kind, "slug": ctx.plan.slug, "request": ctx.request,
                "layout": agents.LAYOUTS[ctx.plan.kind], "skills": ctx.skills_text,
                "mode": "RÉVISION" if ctx.files else "CRÉATION",
                "mode_instructions": agents.MODE_TEXT["RÉVISION" if ctx.files else "CRÉATION"],
                "files": agents.files_context(ctx.files),
                "error": error or "Aucune.", "feedback": feedback or "Aucun.",
            })
            new_files, deletes, summary = agents.parse_files(text)
        except ValueError as e:
            error = await fail("format", f"Ta réponse était inexploitable : {e}")
            continue

        # 2. Validation et normalisation déterministes
        merged = agents.merge_files(ctx.files, new_files, deletes)
        files, errors, fixes = await asyncio.to_thread(siteops.normalize_project, ctx.plan.kind, merged)
        ctx.files = files if not errors else merged
        if errors:
            error = await fail("validation", "Corrige ces problèmes :\n- " + "\n- ".join(errors), summary)
            continue
        await ctx.emit("files_generated", {"attempt": n, "summary": summary, "files": sorted(files), "fixes": fixes})

        # 3. Build des images
        await ctx.emit("tool_call", {"tool": "docker_build", "attempt": n, "message": "Construction des images Docker..."})
        try:
            ok, log = await _blocking(siteops.build_candidate, ctx.task_id, n, ctx.plan.kind, files)
        except asyncio.TimeoutError:
            ok, log = False, f"Le build a dépassé {config.BUILD_TIMEOUT}s."
        if not ok:
            error = await fail("build", log, summary)
            await asyncio.to_thread(siteops.cleanup_sandbox, ctx.task_id, n)
            continue

        # 4. Lancement dans le sandbox et sonde HTTP
        await ctx.emit("tool_call", {"tool": "sandbox_run", "attempt": n, "message": "Lancement dans le sandbox (réseau interne) et sonde HTTP..."})
        ok, log = await _blocking(siteops.run_candidate, ctx.task_id, n, ctx.plan.kind, timeout=config.PROBE_TIMEOUT * 3 + 60)
        if not ok:
            error = await fail("run", log, summary)
            await asyncio.to_thread(siteops.cleanup_sandbox, ctx.task_id, n)
            continue

        # 5. Route d'aperçu pour l'humain
        ok, log, url = await _blocking(siteops.expose_preview, ctx.task_id, n, ctx.plan.kind, timeout=60)
        if not ok:
            error = await fail("nginx", log, summary)
            await asyncio.to_thread(siteops.cleanup_sandbox, ctx.task_id, n)
            continue

        ctx.history.append({"attempt": n, "stage": "ok", "error": "", "summary": summary})
        await ctx.emit("attempt_success", {"attempt": n, "message": "Le site démarre et répond dans le sandbox."})
        return Candidate(attempt=n, preview_url=url)

    return None


# --- Curator ----------------------------------------------------------------


def _history_text(ctx: Ctx) -> str:
    lines = []
    for h in ctx.history:
        status = "SUCCESS" if h["stage"] == "ok" else f"FAILURE ({h['stage']})"
        detail = f": {h['error'][:500]}" if h["error"] else ""
        lines.append(f"- attempt {h['attempt']} {status} - what the agent says it did: {h['summary'] or '?'}{detail}")
    return "\n".join(lines) or "(none)"


async def reflect(ctx: Ctx, outcome: str) -> int:
    """Demande au Curator des leçons. Ne fait que créer des PROPOSITIONS à valider par un humain."""
    trivial = outcome == "deployed" and ctx.attempt_no <= 1 and not ctx.feedback_log
    if trivial:
        return 0
    try:
        existing = skills.list_skills()
        context, _ = skills.build_context(list(existing)[:6])
        text = await _llm(agents.curator_chain, {
            "kind": ctx.plan.kind, "request": ctx.request[:500], "outcome": outcome,
            "history": _history_text(ctx), "feedback": "\n".join(ctx.feedback_log) or "None.",
            "skills": context, "names": ", ".join(existing),
        })
        count = 0
        for update in agents.parse_curator(text, set(existing)):
            if skills.validate_lesson(update.content):
                continue
            skills.add_proposal(ctx.task_id, update.skill, update.action, update.content, update.rationale, update.description)
            count += 1
        if count:
            await ctx.emit("skill_proposals", {"count": count, "message": f"{count} mise(s) à jour de skills proposée(s) : onglet Skills."})
        return count
    except Exception:
        logger.exception("Réflexion du Curator échouée (ignorée)")
        return 0


async def finish(ctx: Ctx, outcome: str, event: str, data: dict, started: float, human_rounds: int) -> None:
    """Réflexion + métriques, puis événement terminal (qui ferme le flux SSE)."""
    proposals = await reflect(ctx, outcome)
    try:
        skills.record_metrics({
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "task_id": ctx.task_id, "kind": ctx.plan.kind,
            "skills": ctx.skill_versions, "attempts": ctx.attempt_no, "human_rounds": human_rounds,
            "outcome": outcome, "duration_s": round(time.time() - started),
        })
    except Exception:
        logger.exception("Écriture des métriques impossible")
    await ctx.emit(event, {**data, "skill_proposals": proposals})


# --- Workflow principal -----------------------------------------------------


async def execute_agent_workflow(task_id: str, request: str, kind_hint: str) -> None:
    emit = make_emitter(task_id)
    await emit("status", {"message": "Tâche en file d'attente..."})
    async with _slots:
        await _run(task_id, request, kind_hint, emit)


async def _run(task_id: str, request: str, kind_hint: str, emit: Emit) -> None:
    started = time.time()
    await emit("status", {"message": f"Démarrage ({config.MODEL_NAME})..."})

    # 1. Planner
    all_skills = skills.list_skills()
    await emit("tool_call", {"tool": "read_skills", "message": f"Catalogue : {', '.join(all_skills) or 'aucun skill'}"})
    plan_text = await _llm(agents.planner_chain, {
        "request": request, "kind_hint": kind_hint, "catalog": skills.catalog_text(all_skills),
    })
    plan = agents.parse_plan(plan_text, request, kind_hint, set(all_skills))
    skills_text, versions = skills.build_context(plan.skills)
    await emit("plan", {"kind": plan.kind, "slug": plan.slug, "summary": plan.summary, "skills": versions})

    ctx = Ctx(task_id, request, plan, emit, skills_text, versions)
    feedback = ""
    human_rounds = 0

    try:
        for round_no in range(1, config.MAX_HUMAN_ROUNDS + 1):
            candidate = await build_loop(ctx, feedback)
            if candidate is None:
                await finish(ctx, "failed", "failed",
                             {"message": f"Aucun site valide après {config.MAX_ATTEMPTS} tentatives."}, started, human_rounds)
                return

            # 2. Validation humaine (le sandbox reste allumé pendant l'attente)
            human_rounds = round_no
            await redis_client.delete(f"decision:{task_id}")
            await set_status(task_id, "awaiting_human")
            await emit("hitl_required", {
                "round": round_no, "max_rounds": config.MAX_HUMAN_ROUNDS, "attempt": candidate.attempt,
                "kind": plan.kind, "slug": plan.slug, "preview_url": candidate.preview_url,
                "summary": ctx.history[-1]["summary"] or plan.summary,
                "files": [{"path": p, "content": c[:8000]} for p, c in sorted(ctx.files.items())],
                "message": "Le site fonctionne dans le sandbox. Ouvre l'aperçu et valide.",
            })
            popped = await redis_client.blpop(f"decision:{task_id}", timeout=config.HITL_TIMEOUT)
            await set_status(task_id, "running")

            decision = json.loads(popped[1]) if popped else None
            if decision and decision.get("approved"):
                await asyncio.to_thread(siteops.stop_sandbox, task_id)   # garde les images pour le déploiement
                break
            await asyncio.to_thread(siteops.cleanup_sandbox, task_id)

            if decision is None:
                await finish(ctx, "timeout", "failed",
                             {"message": f"Aucune décision humaine en {config.HITL_TIMEOUT}s : tâche annulée."}, started, human_rounds)
                return

            feedback = decision.get("feedback") or "Rejeté sans commentaire."
            ctx.feedback_log.append(feedback)
            if decision.get("abort") or round_no == config.MAX_HUMAN_ROUNDS:
                await finish(ctx, "rejected", "rejected", {"message": f"Annulé par l'humain : {feedback}"}, started, human_rounds)
                return
            await emit("status", {"message": "Rejet reçu : retour du commentaire au Coder."})
        else:
            await finish(ctx, "rejected", "rejected", {"message": "Nombre maximal de tours de validation atteint."}, started, human_rounds)
            return

        # 3. Déploiement
        await emit("tool_call", {"tool": "deploy", "message": "Déploiement : conteneurs définitifs et route nginx..."})
        # Les images validées dans le sandbox sont réutilisées telles quelles (retaguées), sans rebuild.
        slug = await asyncio.to_thread(siteops.unique_slug, plan.slug)
        ok, log, url = await _blocking(siteops.deploy_candidate, task_id, candidate.attempt, plan.kind, slug,
                                       timeout=config.PROBE_TIMEOUT * 3 + 60)
        if not ok:
            await finish(ctx, "deploy_failed", "failed", {"message": log}, started, human_rounds)
            return
        await emit("deployed", {"url": url, "slug": slug, "kind": plan.kind})
        await finish(ctx, "deployed", "completed",
                     {"message": f"Site déployé : {url}", "url": url, "slug": slug, "kind": plan.kind}, started, human_rounds)
    finally:
        await asyncio.to_thread(siteops.cleanup_sandbox, task_id)


async def run_workflow_safely(task_id: str, request: str, kind_hint: str) -> None:
    try:
        await execute_agent_workflow(task_id, request, kind_hint)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.exception("Workflow %s en erreur", task_id)
        await make_emitter(task_id)("failed", {"message": f"Erreur interne : {type(e).__name__}: {e}"})
    finally:
        await set_status(task_id, "done")
