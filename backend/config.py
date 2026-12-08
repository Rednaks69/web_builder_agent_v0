"""Configuration centrale. Tout se règle par variables d'environnement (fichier .env du compose)."""
import os
from pathlib import Path


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


# --- Modèle ---------------------------------------------------------------
OLLAMA_URL = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
MODEL_NAME = os.getenv("MODEL_NAME", "qwen2.5-coder:7b")
NUM_CTX = _int("NUM_CTX", 16384)          # prompt + fichiers actuels + erreurs + sortie
NUM_PREDICT = _int("NUM_PREDICT", 6000)   # sortie maximale du Coder (plusieurs fichiers)
LLM_TIMEOUT = _int("LLM_TIMEOUT", 900)    # secondes par appel au modèle

# --- Services -------------------------------------------------------------
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
API_KEY = os.getenv("API_KEY", "")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",")]

# --- Stockage -------------------------------------------------------------
DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
SKILLS_DIR = DATA_DIR / "skills"
WORK_DIR = DATA_DIR / "work"
NGINX_SITES_DIR = Path(os.getenv("NGINX_SITES_DIR", "/data/nginx"))
METRICS_FILE = DATA_DIR / "metrics.jsonl"
SKILLS_SEED_DIR = Path(__file__).parent / "skills_seed"

# --- Réseau / nginx -------------------------------------------------------
BASE_DOMAIN = os.getenv("BASE_DOMAIN", "localhost")
EDGE_PORT = os.getenv("EDGE_PORT", "8080")
SANDBOX_NETWORK = os.getenv("SANDBOX_NETWORK", "site_agent_sandbox")  # interne : sans accès internet
SITES_NETWORK = os.getenv("SITES_NETWORK", "site_agent_sites")
EDGE_LABEL = "site-agent.role=edge"
EDGE_HOST = os.getenv("EDGE_HOST", "edge")  # nom du service nginx, joignable depuis le réseau sandbox

# --- Boucles et limites ---------------------------------------------------
MAX_ATTEMPTS = _int("MAX_ATTEMPTS", 6)            # tentatives de correction par tour de validation
MAX_HUMAN_ROUNDS = _int("MAX_HUMAN_ROUNDS", 3)    # allers-retours avec l'humain
TASK_CONCURRENCY = _int("TASK_CONCURRENCY", 1)    # tâches simultanées (GPU et builds)
BUILD_TIMEOUT = _int("BUILD_TIMEOUT", 600)
PROBE_TIMEOUT = _int("PROBE_TIMEOUT", 60)
HITL_TIMEOUT = _int("HITL_TIMEOUT", 1800)
STREAM_TTL = _int("STREAM_TTL", 7200)

MAX_FILES = _int("MAX_FILES", 30)
MAX_FILE_CHARS = _int("MAX_FILE_CHARS", 60000)
MAX_TOTAL_CHARS = _int("MAX_TOTAL_CHARS", 300000)

# --- Skills ---------------------------------------------------------------
SKILLS_MAX_CHARS = _int("SKILLS_MAX_CHARS", 8000)   # total injecté dans le prompt
SKILL_FILE_MAX = _int("SKILL_FILE_MAX", 10000)      # taille maximale d'un fichier de skill
LESSON_MAX_CHARS = _int("LESSON_MAX_CHARS", 600)    # taille maximale d'une leçon proposée

# --- Limites des conteneurs générés --------------------------------------
CONTAINER_MEM = os.getenv("CONTAINER_MEM", "768m")
CONTAINER_CPUS = float(os.getenv("CONTAINER_CPUS", "1.0"))
CONTAINER_PIDS = _int("CONTAINER_PIDS", 256)
