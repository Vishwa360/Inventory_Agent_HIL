from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
DATASET_PATH = ROOT_DIR / "data" / "inventory_dataset_example.csv"
ARTIFACTS_DIR = ROOT_DIR / "artifacts"
DEFAULT_DB_PATH = ARTIFACTS_DIR / "inventory.db"
DEFAULT_SENT_EMAIL_LOG_PATH = ARTIFACTS_DIR / "sent_emails.jsonl"

load_dotenv(ROOT_DIR / ".env")


def ensure_artifacts_dir() -> Path:
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    return ARTIFACTS_DIR


def get_database_path() -> Path:
    ensure_artifacts_dir()
    return Path(os.getenv("INVENTORY_DB_PATH", DEFAULT_DB_PATH))


def get_sent_email_log_path() -> Path:
    ensure_artifacts_dir()
    return Path(os.getenv("SENT_EMAIL_LOG_PATH", DEFAULT_SENT_EMAIL_LOG_PATH))


def get_agent_model() -> str:
    return os.getenv("AGENT_MODEL", "openai:gpt-4.1-mini")


def validate_model_environment() -> None:
    model = get_agent_model()
    if model.startswith("openai:") and not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError(
            "OPENAI_API_KEY is required for the default OpenAI-backed agent and MCP tools."
        )


def get_mcp_host() -> str:
    return os.getenv("MCP_HOST", "127.0.0.1")


def get_mcp_port() -> int:
    return int(os.getenv("MCP_PORT", "8000"))


def get_mcp_url() -> str:
    return os.getenv("MCP_URL", f"http://{get_mcp_host()}:{get_mcp_port()}/mcp")
