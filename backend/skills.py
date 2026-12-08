"""Skills = fichiers Markdown versionnés que l'agent charge dans son prompt.

Cycle de vie : le Curator PROPOSE une leçon -> un humain l'accepte -> elle est ajoutée au skill
(version +1, ancienne version archivée). Rien n'est jamais modifié sans validation humaine.
"""
import json
import re
import shutil
import time
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

import config

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
LESSONS_HEADER = "## Lessons learned"
LEGACY_LESSONS_HEADERS = ("## Leçons apprises",)  # skills written before the switch to English keep working

# Garde-fou minimal contre l'injection : une leçon ne doit contenir ni URL ni commande.
UNSAFE_RE = re.compile(
    r"https?://|\bcurl\b|\bwget\b|\bsudo\b|rm\s+-rf|\bdocker\b|\bchmod\b|\beval\(|\bexec\(|"
    r"ignore (all|previous|tes|les)|oublie (tes|les) instructions",
    re.I,
)

PROPOSALS_DIR = config.SKILLS_DIR / ".proposals"
HISTORY_DIR = config.SKILLS_DIR / ".history"


@dataclass
class Skill:
    name: str
    description: str
    version: int
    body: str

    def to_dict(self) -> dict:
        return asdict(self)


# --- Lecture / écriture ----------------------------------------------------


def _split(text: str) -> tuple[dict, str]:
    meta: dict = {}
    body = text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            for line in text[3:end].strip().splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip()
            body = text[end + 4:].lstrip("\n")
    return meta, body


def _render(name: str, description: str, version: int, body: str) -> str:
    description = " ".join(description.split())
    return f"---\nname: {name}\ndescription: {description}\nversion: {version}\n---\n{body.strip()}\n"


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def ensure_seeded() -> None:
    """Copie les skills de départ dans le volume, sans jamais écraser un fichier existant."""
    config.SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)
    if not config.SKILLS_SEED_DIR.exists():
        return
    for seed in config.SKILLS_SEED_DIR.glob("*.md"):
        dest = config.SKILLS_DIR / seed.name
        if not dest.exists():
            shutil.copyfile(seed, dest)


def list_skills() -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    if not config.SKILLS_DIR.exists():
        return skills
    for path in sorted(config.SKILLS_DIR.glob("*.md")):
        meta, body = _split(path.read_text(encoding="utf-8"))
        name = path.stem
        try:
            version = int(meta.get("version", "1"))
        except ValueError:
            version = 1
        skills[name] = Skill(name, meta.get("description", ""), version, body.strip())
    return skills


def catalog_text(skills: Optional[dict[str, Skill]] = None) -> str:
    skills = skills if skills is not None else list_skills()
    return "\n".join(f"- {s.name} : {s.description}" for s in skills.values()) or "(aucun skill)"


def build_context(names: list[str]) -> tuple[str, dict[str, int]]:
    """Texte à injecter dans le prompt + versions utilisées (pour les métriques)."""
    skills = list_skills()
    chunks: list[str] = []
    versions: dict[str, int] = {}
    remaining = config.SKILLS_MAX_CHARS
    for name in names:
        skill = skills.get(name)
        if not skill or remaining <= 0:
            continue
        body = skill.body if len(skill.body) <= remaining else skill.body[:remaining] + "\n[... tronqué]"
        chunks.append(f"### Skill : {skill.name} (v{skill.version})\n{body}")
        versions[name] = skill.version
        remaining -= len(body)
    return "\n\n".join(chunks), versions


# --- Propositions de mise à jour ------------------------------------------


def validate_lesson(content: str) -> Optional[str]:
    """Retourne un message d'erreur, ou None si la leçon est acceptable."""
    text = " ".join(content.split())
    if len(text) < 15:
        return "Leçon trop courte."
    if len(text) > config.LESSON_MAX_CHARS:
        return f"Leçon trop longue (max {config.LESSON_MAX_CHARS} caractères)."
    if UNSAFE_RE.search(text):
        return "Leçon refusée : contient une URL, une commande ou une consigne suspecte."
    return None


def _proposal_path(pid: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{12}", pid):
        raise ValueError("Identifiant de proposition invalide.")
    return PROPOSALS_DIR / f"{pid}.json"


def add_proposal(task_id: str, skill: str, action: str, content: str, rationale: str, description: str = "") -> dict:
    pid = uuid.uuid4().hex[:12]
    proposal = {
        "id": pid,
        "task_id": task_id,
        "skill": skill,
        "action": action,                      # "append" ou "create"
        "content": " ".join(content.split()),
        "rationale": " ".join(rationale.split())[:500],
        "description": " ".join(description.split())[:200],
        "status": "pending",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _write(_proposal_path(pid), json.dumps(proposal, ensure_ascii=False, indent=2))
    return proposal


def list_proposals(status: Optional[str] = "pending") -> list[dict]:
    if not PROPOSALS_DIR.exists():
        return []
    items = []
    for path in PROPOSALS_DIR.glob("*.json"):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if status is None or item.get("status") == status:
            items.append(item)
    return sorted(items, key=lambda p: p.get("created_at", ""), reverse=True)


def _load_proposal(pid: str) -> dict:
    path = _proposal_path(pid)
    if not path.exists():
        raise ValueError("Proposition introuvable.")
    return json.loads(path.read_text(encoding="utf-8"))


def _archive(path: Path, name: str, version: int) -> None:
    dest = HISTORY_DIR / name / f"v{version}-{time.strftime('%Y%m%d-%H%M%S')}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, dest)


def _apply(proposal: dict) -> None:
    name = proposal["skill"]
    if not NAME_RE.fullmatch(name):
        raise ValueError("Nom de skill invalide.")
    path = config.SKILLS_DIR / f"{name}.md"
    lesson = " ".join(proposal["content"].split())
    error = validate_lesson(lesson)
    if error:
        raise ValueError(error)

    if proposal["action"] == "create":
        if path.exists():
            raise ValueError("Ce skill existe déjà.")
        description = proposal.get("description") or "Skill created by the agent."
        body = f"# {name}\n\n- {lesson}\n\n{LESSONS_HEADER}\n"
        _write(path, _render(name, description, 1, body))
        return

    if not path.exists():
        raise ValueError("Skill introuvable.")
    meta, body = _split(path.read_text(encoding="utf-8"))
    try:
        version = int(meta.get("version", "1"))
    except ValueError:
        version = 1
    _archive(path, name, version)
    entry = f"- ({time.strftime('%Y-%m-%d')}) {lesson}"
    if any(header in body for header in (LESSONS_HEADER, *LEGACY_LESSONS_HEADERS)):
        body = body.rstrip() + "\n" + entry
    else:
        body = body.rstrip() + f"\n\n{LESSONS_HEADER}\n{entry}"
    rendered = _render(name, meta.get("description", ""), version + 1, body)
    if len(rendered) > config.SKILL_FILE_MAX:
        raise ValueError("Skill trop long : consolide-le manuellement avant d'ajouter une leçon.")
    _write(path, rendered)


def accept_proposal(pid: str) -> dict:
    proposal = _load_proposal(pid)
    if proposal["status"] != "pending":
        raise ValueError("Cette proposition a déjà été traitée.")
    _apply(proposal)
    proposal["status"] = "accepted"
    _write(_proposal_path(pid), json.dumps(proposal, ensure_ascii=False, indent=2))
    return proposal


def reject_proposal(pid: str) -> dict:
    proposal = _load_proposal(pid)
    if proposal["status"] != "pending":
        raise ValueError("Cette proposition a déjà été traitée.")
    proposal["status"] = "rejected"
    _write(_proposal_path(pid), json.dumps(proposal, ensure_ascii=False, indent=2))
    return proposal


# --- Métriques : preuve que les skills améliorent (ou non) le résultat -----


def record_metrics(entry: dict) -> None:
    config.METRICS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with config.METRICS_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def metrics_summary() -> dict:
    rows: list[dict] = []
    if config.METRICS_FILE.exists():
        for line in config.METRICS_FILE.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    def aggregate(group: list[dict]) -> dict:
        n = len(group)
        return {
            "tasks": n,
            "success_rate": round(sum(1 for r in group if r.get("outcome") == "deployed") / n, 2) if n else 0,
            "avg_attempts": round(sum(r.get("attempts", 0) for r in group) / n, 2) if n else 0,
            "avg_human_rounds": round(sum(r.get("human_rounds", 0) for r in group) / n, 2) if n else 0,
        }

    by_kind: dict[str, list[dict]] = {}
    by_skill: dict[str, list[dict]] = {}
    for row in rows:
        by_kind.setdefault(row.get("kind", "?"), []).append(row)
        for name, version in (row.get("skills") or {}).items():
            by_skill.setdefault(f"{name} v{version}", []).append(row)

    return {
        "total_tasks": len(rows),
        "by_kind": {k: aggregate(v) for k, v in sorted(by_kind.items())},
        "by_skill_version": {k: aggregate(v) for k, v in sorted(by_skill.items())},
    }
