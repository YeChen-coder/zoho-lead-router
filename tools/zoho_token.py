"""One-time Zoho OAuth setup.

Swaps the short-lived Self Client grant code in .env for a refresh token,
saves it back into .env, clears the grant code, and checks the connection
by listing the CRM users. Never prints a secret.

    uv run python tools/zoho_token.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import requests
from dotenv import dotenv_values, set_key

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def fail(msg: str) -> None:
    print(f"ERROR: {msg}")
    sys.exit(1)


def main() -> None:
    if not ENV_PATH.exists():
        fail(f"{ENV_PATH} not found - copy .env.example to .env first")
    env = dotenv_values(ENV_PATH)
    accounts = (env.get("ZOHO_ACCOUNTS_URL") or "https://accounts.zoho.com").rstrip("/")
    client_id = env.get("ZOHO_CLIENT_ID") or ""
    client_secret = env.get("ZOHO_CLIENT_SECRET") or ""
    grant = env.get("ZOHO_GRANT_CODE") or ""
    refresh = env.get("ZOHO_REFRESH_TOKEN") or ""

    if not client_id or not client_secret:
        fail("ZOHO_CLIENT_ID / ZOHO_CLIENT_SECRET are empty in .env")

    if grant:
        r = requests.post(
            f"{accounts}/oauth/v2/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "client_secret": client_secret,
                "code": grant,
            },
            timeout=30,
        )
        data = r.json()
        if "refresh_token" not in data:
            # error codes only, no secrets: invalid_code = expired or already used,
            # invalid_client = wrong ID/secret or wrong data centre
            fail(f"token exchange failed: {data.get('error', r.status_code)}")
        refresh = data["refresh_token"]
        api_domain = data.get("api_domain", "https://www.zohoapis.com")
        set_key(str(ENV_PATH), "ZOHO_REFRESH_TOKEN", refresh, quote_mode="never")
        set_key(str(ENV_PATH), "ZOHO_API_DOMAIN", api_domain, quote_mode="never")
        set_key(str(ENV_PATH), "ZOHO_GRANT_CODE", "", quote_mode="never")
        print(f"Saved refresh token to .env (API domain {api_domain}); grant code cleared.")
        access = data["access_token"]
    elif refresh:
        r = requests.post(
            f"{accounts}/oauth/v2/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh,
            },
            timeout=30,
        )
        data = r.json()
        if "access_token" not in data:
            fail(f"refresh failed: {data.get('error', r.status_code)}")
        access = data["access_token"]
        api_domain = env.get("ZOHO_API_DOMAIN") or data.get("api_domain", "https://www.zohoapis.com")
    else:
        fail("ZOHO_GRANT_CODE is empty - generate a new code in the Self Client and paste it into .env")

    headers = {"Authorization": f"Zoho-oauthtoken {access}"}
    org = requests.get(f"{api_domain}/crm/v8/org", headers=headers, timeout=30)
    users = requests.get(
        f"{api_domain}/crm/v8/users", headers=headers, params={"type": "AllUsers"}, timeout=30
    )
    if org.status_code != 200:
        fail(f"CRM org check failed: HTTP {org.status_code} {org.text[:200]}")
    o = org.json()["org"][0]
    print(f"Connected to CRM org '{o.get('company_name')}' (edition: {o.get('license_details', {}).get('paid_type', '?')})")
    if users.status_code == 200:
        for u in users.json().get("users", []):
            print(f"  user: {u.get('full_name')} | {u.get('status')} | role {u.get('role', {}).get('name')}")
    else:
        print(f"  (could not list users: HTTP {users.status_code})")


if __name__ == "__main__":
    main()
