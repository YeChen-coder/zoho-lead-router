"""Settings from environment variables (.env locally, function env vars in the cloud)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Settings:
    zoho_accounts_url: str
    zoho_api_domain: str
    zoho_client_id: str
    zoho_client_secret: str
    zoho_refresh_token: str
    gemini_api_key: str
    gemini_model: str
    gemini_thinking: str
    gemini_fallback_models: tuple
    tavily_api_key: str
    default_phone_region: str
    routing_file: Path
    runs_dir: Path

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv(ROOT / ".env")
        missing = [k for k in ("ZOHO_CLIENT_ID", "ZOHO_CLIENT_SECRET", "ZOHO_REFRESH_TOKEN", "GEMINI_API_KEY", "TAVILY_API_KEY")
                   if not os.getenv(k)]
        if missing:
            raise SystemExit(f"Missing settings in .env: {', '.join(missing)}")
        return cls(
            zoho_accounts_url=os.getenv("ZOHO_ACCOUNTS_URL", "https://accounts.zoho.com"),
            zoho_api_domain=os.getenv("ZOHO_API_DOMAIN", "https://www.zohoapis.com"),
            zoho_client_id=os.environ["ZOHO_CLIENT_ID"],
            zoho_client_secret=os.environ["ZOHO_CLIENT_SECRET"],
            zoho_refresh_token=os.environ["ZOHO_REFRESH_TOKEN"],
            gemini_api_key=os.environ["GEMINI_API_KEY"],
            gemini_model=os.getenv("GEMINI_MODEL") or "gemini-3.5-flash",
            gemini_thinking=os.getenv("GEMINI_THINKING") or "low",
            gemini_fallback_models=tuple(m.strip() for m in (os.getenv("GEMINI_FALLBACK_MODELS")
                                         or "gemini-3.5-flash-lite,gemini-2.5-flash").split(",") if m.strip()),
            tavily_api_key=os.environ["TAVILY_API_KEY"],
            default_phone_region=os.getenv("DEFAULT_PHONE_REGION", "CA"),
            routing_file=Path(os.getenv("ROUTING_FILE", ROOT / "routing.json")),
            runs_dir=Path(os.getenv("RUNS_DIR", ROOT / "runs")),
        )
