"""Central configuration, read once from environment variables (.env supported)."""
import os

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


# --- LLM (any OpenAI-compatible endpoint; Groq by default) -------------------
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("GROQ_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")

# --- Vector store -------------------------------------------------------------
CHROMA_DIR = os.getenv("CHROMA_DIR", "chroma_db")
# "default" = Chroma's bundled MiniLM model, "hash" = tiny offline fallback (tests)
EMBEDDINGS = os.getenv("EMBEDDINGS", "default")
TOP_K_TABLES = _int("TOP_K_TABLES", 5)

# --- Query safety limits ------------------------------------------------------
MAX_ROWS = _int("MAX_ROWS", 500)
QUERY_TIMEOUT_S = _int("QUERY_TIMEOUT_S", 20)
MAX_TABLES = _int("MAX_TABLES", 300)

# --- Sessions / abuse protection ----------------------------------------------
SESSION_TTL_MIN = _int("SESSION_TTL_MIN", 120)
QUERIES_PER_MIN = _int("QUERIES_PER_MIN", 20)
CONNECTS_PER_MIN = _int("CONNECTS_PER_MIN", 10)
INDEX_WORKERS = _int("INDEX_WORKERS", 4)
# Set true on a public deployment so users can't point the app at your internal network.
BLOCK_PRIVATE_HOSTS = _bool("BLOCK_PRIVATE_HOSTS", False)
ENABLE_DEMO = _bool("ENABLE_DEMO", True)

DEMO_DIR = os.getenv("DEMO_DIR", "demo_data")
KNOWLEDGE_DIR = os.getenv("KNOWLEDGE_DIR", "knowledge")
