"""Assemble the Catalyst project in deploy/catalyst/build/ (git-ignored).

Copies the lead_router package, routing.json and the function entry point, and
writes catalyst-config.json with the environment variables taken from .env, so
no secret is ever stored in a tracked file.

    uv run python tools/build_catalyst.py [--stack python_3_12]
    cd deploy/catalyst/build && catalyst deploy --only functions
"""
from __future__ import annotations

import argparse
import json
import secrets
import shutil
from pathlib import Path

from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "deploy" / "catalyst"
BUILD = SRC / "build"
FN = "lead_router"

ENV_KEYS = [
    "ZOHO_ACCOUNTS_URL", "ZOHO_API_DOMAIN", "ZOHO_CLIENT_ID", "ZOHO_CLIENT_SECRET", "ZOHO_REFRESH_TOKEN",
    "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_THINKING", "GEMINI_FALLBACK_MODELS", "TAVILY_API_KEY", "DEFAULT_PHONE_REGION", "ROUTER_SHARED_SECRET",
]
REQUIREMENTS = [
    "requests>=2.31", "python-dotenv>=1.0", "google-genai>=1.47.0", "tavily-python>=0.8.5",
    "pydantic>=2.13", "cleanco>=2.3", "rapidfuzz>=3.13.0", "tldextract>=5.3.0", "phonenumbers>=9.0",
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stack", default="python_3_12")
    args = ap.parse_args()

    env_path = ROOT / ".env"
    env = dotenv_values(env_path)
    if not env.get("ROUTER_SHARED_SECRET"):
        set_key(str(env_path), "ROUTER_SHARED_SECRET", secrets.token_urlsafe(24), quote_mode="never")
        env = dotenv_values(env_path)
        print("Generated ROUTER_SHARED_SECRET in .env (the Cliq bot sends it in a header).")

    fn_dir = BUILD / "functions" / FN
    if fn_dir.exists():
        shutil.rmtree(fn_dir)
    fn_dir.mkdir(parents=True)
    shutil.copytree(ROOT / "src" / "lead_router", fn_dir / "lead_router",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copy(SRC / "main.py", fn_dir / "main.py")
    shutil.copy(ROOT / "routing.json", fn_dir / "routing.json")
    (fn_dir / "requirements.txt").write_text("\n".join(REQUIREMENTS) + "\n", encoding="utf-8")
    config = {
        "deployment": {
            "name": FN,
            "stack": args.stack,
            "type": "advancedio",
            "env_variables": {k: env[k] for k in ENV_KEYS if env.get(k)},
        },
        "execution": {"main": "main.py"},
    }
    (fn_dir / "catalyst-config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    cat_json = BUILD / "catalyst.json"
    if not cat_json.exists():
        cat_json.write_text(json.dumps({"functions": {"targets": [FN], "ignore": [], "source": "functions"}}, indent=2),
                            encoding="utf-8")
    print(f"Built {fn_dir} ({len(config['deployment']['env_variables'])} env vars, stack {args.stack}).")


if __name__ == "__main__":
    main()
