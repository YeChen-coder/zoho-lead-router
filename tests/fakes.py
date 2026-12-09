"""In-memory stand-ins for Zoho CRM and the researcher, same method names."""
from __future__ import annotations

from typing import Dict, List, Optional

from lead_router.models import CompanyResearch, Source
from lead_router.normalize import clean_name, domain_of, normalize_phone
from lead_router.retry import TemporaryError, with_retry


class FakeCRM:
    def __init__(self, records: Optional[List[Dict]] = None, fail_writes: int = 0):
        self.records: Dict[str, Dict] = {}
        self.notes: Dict[str, List[Dict]] = {}
        self.tasks: List[Dict] = []
        self.users_list = [
            {"id": "u1", "full_name": "Sales Manager", "email": "owner@example.com"},
            {"id": "u2", "full_name": "Ontario Rep", "email": "on@example.com"},
            {"id": "u3", "full_name": "Canada Rep", "email": "ca@example.com"},
        ]
        self._next = 100
        self.fail_writes = fail_writes  # temporary 503s before writes succeed
        self.on_retry = None
        self.write_calls = 0
        for r in records or []:
            self._insert(dict(r))

    def _insert(self, data: Dict) -> str:
        rid = str(data.get("id") or self._next)
        self._next += 1
        data["id"] = rid
        self.records[rid] = data
        return rid

    def _write(self, fn, what):
        def once():
            self.write_calls += 1
            if self.fail_writes > 0:
                self.fail_writes -= 1
                raise TemporaryError("simulated HTTP 503", status=503)
            return fn()
        return with_retry(once, what, base_delay=0, on_retry=self.on_retry, sleep=lambda s: None)

    # metadata
    def picklist(self, field: str) -> List[str]:
        return {"Billing_State": ["Ontario", "Quebec"], "Billing_Country": ["Canada"], "Industry": ["Manufacturing"]}.get(field, [])

    def record_url(self, rid: str) -> str:
        return f"https://crm.example/{rid}"

    def users(self):
        return self.users_list

    def current_user(self):
        return self.users_list[0]

    # accounts
    def find_candidates(self, terms):
        out = []
        for r in self.records.values():
            web, name, phone = (r.get("Website") or "").lower(), clean_name(r.get("Account_Name")), r.get("Phone") or ""
            if (terms.get("domain_core") and terms["domain_core"] in web) or \
               any(w in name for w in terms.get("name_words") or []) or \
               (terms.get("phone_tail") and phone.replace("-", "").replace(" ", "").endswith(terms["phone_tail"][-4:])):
                out.append(dict(r))
        return out

    def get_account(self, rid):
        return dict(self.records[rid])

    def create_account(self, data):
        def do():
            if data.get("Website"):
                for rid, r in self.records.items():
                    if r.get("Website") == data["Website"]:
                        r.update(data)
                        return rid, "update"
            return self._insert(dict(data)), "insert"
        return self._write(do, "create account")

    def update_account(self, rid, data):
        return self._write(lambda: self.records[rid].update(data), "update account")

    def note_titles(self, rid):
        return [n["title"] for n in self.notes.get(rid, [])]

    def add_note(self, rid, title, content):
        return self._write(lambda: self.notes.setdefault(rid, []).append({"title": title, "content": content}), "add note")

    def open_task_exists(self, subject):
        return any(t["subject"] == subject for t in self.tasks)

    def create_task(self, subject, description, owner_id, account_id):
        self.tasks.append({"subject": subject, "description": description, "owner": owner_id, "account": account_id})
        return str(len(self.tasks))


class FakeResearcher:
    def __init__(self, answers: Dict[str, CompanyResearch]):
        self.answers = answers
        self.calls = 0
        self.on_retry = None

    def research(self, query, industries=None):
        self.calls += 1
        return self.answers[query]


def company(query, name, website=None, phone=None, city=None, region=None, country="Canada", **kw) -> CompanyResearch:
    return CompanyResearch(
        query=query, found=True, company_name=name, website=website, domain=domain_of(website),
        phone=normalize_phone(phone), city=city, region=region, country=country,
        description=kw.pop("description", f"{name} test company."),
        sources=[Source(url=(website or "https://example.org/x"), title=name)], confidence="high", **kw,
    )
