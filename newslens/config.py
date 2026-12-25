from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MAX_ARTICLE_CHARS = 60_000


def load_dotenv_file(env_path: Path | None = None) -> None:
    """Load simple KEY=VALUE pairs from .env into os.environ if not already set."""
    target = env_path or (BASE_DIR / ".env")
    if not target.is_file():
        return
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class AppConfig:
    secret_key: str
    debug: bool
    db_path: Path
    supabase_url: str
    supabase_anon_key: str
    ai_provider: str
    ai_api_key: str
    ai_model: str
    ai_base_url: str
    ai_timeout_seconds: int
    spacy_model: str
    brave_search_api_key: str = ""

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_anon_key)

    @property
    def ai_enabled(self) -> bool:
        provider = self.ai_provider.lower()
        if provider in {"", "none", "off", "disabled"}:
            return False
        if provider == "openai_compatible":
            return bool(self.ai_base_url and self.ai_model)
        return bool(self.ai_api_key)


def get_config() -> AppConfig:
    load_dotenv_file()
    raw_db = os.environ.get("NEWSLENS_DB_PATH", str(BASE_DIR / "newslens.sqlite3"))
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path
    try:
        ai_timeout = max(5, min(60, int(os.environ.get("AI_TIMEOUT_SECONDS", "20"))))
    except ValueError:
        ai_timeout = 20
    return AppConfig(
        secret_key=os.environ.get("NEWSLENS_SECRET_KEY", "local-development-key-change-me"),
        debug=os.environ.get("NEWSLENS_DEBUG", "0") == "1",
        db_path=db_path,
        supabase_url=os.environ.get("SUPABASE_URL", "").strip().rstrip("/"),
        supabase_anon_key=os.environ.get("SUPABASE_ANON_KEY", "").strip(),
        ai_provider=os.environ.get("AI_PROVIDER", "none").strip().lower(),
        ai_api_key=os.environ.get("AI_API_KEY", "").strip(),
        ai_model=os.environ.get("AI_MODEL", "").strip(),
        ai_base_url=os.environ.get("AI_BASE_URL", "").strip().rstrip("/"),
        ai_timeout_seconds=ai_timeout,
        spacy_model=os.environ.get("NEWSLENS_SPACY_MODEL", "en_core_web_sm").strip(),
        brave_search_api_key=os.environ.get("BRAVE_SEARCH_API_KEY", "").strip(),
    )
