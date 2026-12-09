"""Small Zoho CRM v8 REST client: OAuth refresh, retries, the calls the pipeline needs.

Plain `requests` instead of the official SDK keeps the retry/idempotency logic
visible and the package small enough for a serverless function.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import requests

from .retry import PermanentError, TemporaryError, with_retry

ACCOUNT_FIELDS = [
    "id", "Account_Name", "Website", "Phone", "Owner", "Industry", "Description",
    "Billing_Street", "Billing_City", "Billing_State", "Billing_Code", "Billing_Country",
]


def _q(value: str) -> str:
    """Make a value safe inside a COQL string literal."""
    return value.replace("\\", "").replace("'", "").replace("%", "")


class ZohoCRM:
    def __init__(
        self,
        accounts_url: str,
        api_domain: str,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        session: Optional[requests.Session] = None,
        on_retry: Optional[Callable[[str, int, float, Exception], None]] = None,
        fault_plan: Optional[List[int]] = None,
        sleep: Callable[[float], None] = time.sleep,
        max_attempts: int = 4,
        token_cache: Optional[Path] = None,
    ):
        self.accounts_url = accounts_url.rstrip("/")
        self.api = api_domain.rstrip("/") + "/crm/v8"
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.session = session or requests.Session()
        self.on_retry = on_retry
        # Demo only: HTTP status codes to fake on the next write calls, e.g. [503, 503]
        self.fault_plan: List[int] = list(fault_plan or [])
        self.sleep = sleep
        self.max_attempts = max_attempts
        self._token: Optional[str] = None
        self._token_exp = 0.0
        # Zoho allows only ~10 new access tokens per 10 minutes per refresh token,
        # so separate runs share one token (valid 1 hour) through a local file.
        self.token_cache = Path(token_cache) if token_cache else None
        self._load_cached_token()
        self._picklists: Dict[str, List[str]] = {}
        self._org: Optional[Dict] = None

    # ---- auth -------------------------------------------------------------
    def _load_cached_token(self) -> None:
        if self.token_cache and self.token_cache.exists():
            try:
                d = json.loads(self.token_cache.read_text(encoding="utf-8"))
                if d.get("client_id") == self.client_id:
                    self._token, self._token_exp = d["token"], float(d["exp"])
            except (ValueError, KeyError):
                pass

    def _save_cached_token(self) -> None:
        if self.token_cache:
            self.token_cache.parent.mkdir(parents=True, exist_ok=True)
            self.token_cache.write_text(
                json.dumps({"client_id": self.client_id, "token": self._token, "exp": self._token_exp}), encoding="utf-8"
            )

    def _access_token(self, force: bool = False) -> str:
        if self._token and not force and time.time() < self._token_exp - 60:
            return self._token
        try:
            r = self.session.post(
                f"{self.accounts_url}/oauth/v2/token",
                data={
                    "grant_type": "refresh_token",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": self.refresh_token,
                },
                timeout=30,
            )
        except (requests.ConnectionError, requests.Timeout) as e:
            raise TemporaryError(f"token refresh network error: {e}")
        if r.status_code == 429 or r.status_code >= 500:
            raise TemporaryError(f"token refresh HTTP {r.status_code}", status=r.status_code)
        data = r.json()
        if data.get("error") == "Access Denied":
            # too many token requests in a short time: wait and try again
            raise TemporaryError("token refresh throttled by Zoho (too many requests)", retry_after=30)
        if "access_token" not in data:
            # invalid_client = wrong ID/secret or wrong data centre
            raise PermanentError(f"token refresh failed: {data.get('error', r.status_code)}", data.get("error"))
        self._token = data["access_token"]
        self._token_exp = time.time() + float(data.get("expires_in", 3600))
        self._save_cached_token()
        return self._token

    # ---- transport --------------------------------------------------------
    def _request(self, method: str, path: str, what: str, params=None, json=None, write: bool = False) -> Dict:
        url = path if path.startswith("http") else f"{self.api}{path}"

        def once() -> Dict:
            if self.fault_plan and write:
                status = self.fault_plan.pop(0)
                raise TemporaryError(f"simulated HTTP {status}", status=status)
            refreshed = False
            while True:
                headers = {"Authorization": f"Zoho-oauthtoken {self._access_token(force=refreshed)}"}
                try:
                    r = self.session.request(method, url, headers=headers, params=params, json=json, timeout=30)
                except (requests.ConnectionError, requests.Timeout) as e:
                    raise TemporaryError(f"network error: {e}")
                if r.status_code == 401 and not refreshed:
                    refreshed = True  # token expired or revoked: refresh once
                    continue
                break
            if r.status_code == 429 or r.status_code >= 500:
                ra = r.headers.get("Retry-After")
                raise TemporaryError(
                    f"HTTP {r.status_code}", status=r.status_code,
                    retry_after=float(ra) if ra and ra.isdigit() else None,
                )
            if r.status_code == 204 or not r.content:
                return {}
            body = r.json()
            if r.status_code >= 400:
                raise PermanentError(f"HTTP {r.status_code}: {body.get('code')} {body.get('message')}", body.get("code"))
            return body

        return with_retry(once, what, max_attempts=self.max_attempts, on_retry=self.on_retry, sleep=self.sleep)

    @staticmethod
    def _first_record(body: Dict, what: str) -> Dict:
        """Write calls answer 200/201/207 with a per-record status."""
        rows = body.get("data") or []
        if not rows:
            raise PermanentError(f"{what}: empty response")
        row = rows[0]
        if row.get("status") != "success":
            raise PermanentError(f"{what}: {row.get('code')} {row.get('message')} {row.get('details')}", row.get("code"))
        return row

    # ---- org / users / metadata ----------------------------------------------
    def org(self) -> Dict:
        if self._org is None:
            self._org = self._request("GET", "/org", "read org")["org"][0]
        return self._org

    def record_url(self, record_id: str, module: str = "Accounts") -> str:
        crm_host = self.accounts_url.replace("://accounts.", "://crm.")
        return f"{crm_host}/crm/org{self.org().get('zgid')}/tab/{module}/{record_id}"

    def users(self) -> List[Dict]:
        body = self._request("GET", "/users", "list users", params={"type": "ActiveUsers"})
        return [
            {"id": u["id"], "full_name": u.get("full_name"), "email": u.get("email"),
             "role": (u.get("role") or {}).get("name"), "status": u.get("status")}
            for u in body.get("users", [])
        ]

    def current_user(self) -> Dict:
        u = self._request("GET", "/users", "current user", params={"type": "CurrentUser"})["users"][0]
        return {"id": u["id"], "full_name": u.get("full_name"), "email": u.get("email")}

    def picklist(self, field: str, module: str = "Accounts") -> List[str]:
        if not self._picklists:
            body = self._request("GET", "/settings/fields", "read field metadata", params={"module": module})
            for f in body.get("fields", []):
                vals = [v["actual_value"] for v in f.get("pick_list_values", []) if v.get("actual_value") != "-None-"]
                if vals:
                    self._picklists[f["api_name"]] = vals
        return self._picklists.get(field, [])

    # ---- accounts -----------------------------------------------------------
    def find_candidates(self, terms: Dict[str, Optional[str]], limit: int = 50) -> List[Dict]:
        """One COQL query pulling anything that shares the domain, a key word of
        the name, or the phone ending. Scoring happens locally in matching.py."""
        conds = []
        if terms.get("domain_core"):
            conds.append(f"Website like '%{_q(terms['domain_core'])}%'")
        for w in terms.get("name_words") or []:
            conds.append(f"Account_Name like '%{_q(w)}%'")
        if terms.get("phone_tail"):
            conds.append(f"Phone like '%{_q(terms['phone_tail'][-4:])}'")
        if not conds:
            return []
        # COQL only accepts two conditions per group: ((a or b) or c) or d
        where = conds[0]
        for c in conds[1:]:
            where = f"({where}) or ({c})" if " or " in where else f"{where} or {c}"
        where = where if len(conds) > 1 else conds[0]
        query = f"select {', '.join(ACCOUNT_FIELDS)} from Accounts where {where} limit {limit}"
        body = self._request("POST", "/coql", "search CRM for duplicates", json={"select_query": query})
        return body.get("data", [])

    def get_account(self, record_id: str) -> Dict:
        body = self._request("GET", f"/Accounts/{record_id}", "read account", params={"fields": ",".join(ACCOUNT_FIELDS)})
        return body["data"][0]

    def create_account(self, data: Dict) -> Tuple[str, str]:
        """Create through Upsert keyed on Website when we have one, so a retry
        of the same create finds the record it already made instead of adding
        a second one. Returns (record_id, 'insert' | 'update')."""
        if data.get("Website"):
            body = self._request(
                "POST", "/Accounts/upsert", "create account",
                json={"data": [data], "duplicate_check_fields": ["Website"]}, write=True,
            )
        else:
            body = self._request("POST", "/Accounts", "create account", json={"data": [data]}, write=True)
        row = self._first_record(body, "create account")
        return str(row["details"]["id"]), row.get("action", "insert")

    def update_account(self, record_id: str, data: Dict) -> None:
        body = self._request("PUT", f"/Accounts/{record_id}", "update account", json={"data": [data]}, write=True)
        self._first_record(body, "update account")

    # ---- notes / tasks --------------------------------------------------------
    def note_titles(self, record_id: str) -> List[str]:
        body = self._request(
            "GET", f"/Accounts/{record_id}/Notes", "read notes", params={"fields": "Note_Title", "per_page": 200}
        )
        return [n.get("Note_Title") or "" for n in body.get("data", [])]

    def add_note(self, record_id: str, title: str, content: str) -> None:
        body = self._request(
            "POST", f"/Accounts/{record_id}/Notes", "add research note",
            json={"data": [{"Note_Title": title, "Note_Content": content}]}, write=True,
        )
        self._first_record(body, "add research note")

    def open_task_exists(self, subject: str) -> bool:
        query = f"select id from Tasks where Subject = '{_q(subject)}' and Status != 'Completed' limit 1"
        body = self._request("POST", "/coql", "check review task", json={"select_query": query})
        return bool(body.get("data"))

    def create_task(self, subject: str, description: str, owner_id: Optional[str], account_id: Optional[str]) -> str:
        task: Dict = {"Subject": subject, "Description": description, "Priority": "High", "Status": "Not Started"}
        if owner_id:
            task["Owner"] = {"id": owner_id}
        if account_id:
            task["What_Id"] = {"id": account_id}
            task["$se_module"] = "Accounts"
        body = self._request("POST", "/Tasks", "create review task", json={"data": [task]}, write=True)
        return str(self._first_record(body, "create review task")["details"]["id"])
