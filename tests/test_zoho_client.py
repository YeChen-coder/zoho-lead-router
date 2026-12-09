"""The real Zoho client against a scripted fake HTTP session."""
import json

import pytest

from lead_router.retry import PermanentError, RetriesExhausted
from lead_router.zoho import ZohoCRM


class Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.content = json.dumps(self._body).encode() if body is not None else b""
        self.headers = headers or {}

    def json(self):
        return self._body


class Session:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.token_calls = 0

    def post(self, url, data=None, timeout=None):  # token endpoint
        self.token_calls += 1
        return Resp(200, {"access_token": f"tok{self.token_calls}", "expires_in": 3600})

    def request(self, method, url, headers=None, params=None, json=None, timeout=None):
        self.calls.append((method, url, headers["Authorization"]))
        return self.script.pop(0)


def client(script, **kw):
    s = Session(script)
    c = ZohoCRM("https://accounts.zohocloud.ca", "https://www.zohoapis.ca", "id", "secret", "refresh",
                session=s, sleep=lambda x: None, **kw)
    return c, s


OK_CREATE = {"data": [{"status": "success", "code": "SUCCESS", "action": "insert", "details": {"id": "42"}}]}


def test_429_and_503_are_retried():
    c, s = client([Resp(429, {"code": "TOO_MANY_REQUESTS"}, {"Retry-After": "2"}), Resp(503, {}), Resp(201, OK_CREATE)])
    assert c.create_account({"Account_Name": "X", "Website": "https://x.ca"}) == ("42", "insert")
    assert len(s.calls) == 3
    assert s.calls[0][1].endswith("/Accounts/upsert")  # create goes through upsert when a website is known


def test_expired_token_is_refreshed_once():
    c, s = client([Resp(401, {"code": "INVALID_TOKEN"}), Resp(201, OK_CREATE)])
    c.create_account({"Account_Name": "X"})
    assert s.token_calls == 2
    assert s.calls[1][2] == "Zoho-oauthtoken tok2"


def test_bad_data_is_not_retried():
    bad = {"data": [{"status": "error", "code": "INVALID_DATA", "message": "invalid data", "details": {"api_name": "Phone"}}]}
    c, s = client([Resp(202, bad)])
    with pytest.raises(PermanentError):
        c.create_account({"Account_Name": "X"})
    assert len(s.calls) == 1


def test_gives_up_after_max_attempts():
    c, s = client([Resp(503, {})] * 4)
    with pytest.raises(RetriesExhausted):
        c.update_account("1", {"Phone": "1"})
    assert len(s.calls) == 4


def test_simulated_faults_only_hit_writes():
    c, s = client([Resp(200, {"data": []}), Resp(201, OK_CREATE)], fault_plan=[503, 503])
    c.find_candidates({"domain_core": "x"})  # duplicate search (POST /coql) is not faulted
    assert c.fault_plan == [503, 503]
    assert c.create_account({"Account_Name": "X"}) == ("42", "insert")  # 2 faults, then the real call
    assert c.fault_plan == [] and len(s.calls) == 2


def test_token_is_shared_between_runs_through_cache(tmp_path):
    cache = tmp_path / "tok.json"
    c1, s1 = client([Resp(200, {"data": []})], token_cache=cache)
    c1.find_candidates({"domain_core": "x"})
    c2, s2 = client([Resp(200, {"data": []})], token_cache=cache)
    c2.find_candidates({"domain_core": "x"})
    assert s1.token_calls == 1 and s2.token_calls == 0  # second run reused the token


def test_token_throttling_is_temporary():
    class Throttled(Session):
        def post(self, url, data=None, timeout=None):
            self.token_calls += 1
            if self.token_calls == 1:
                return Resp(400, {"error": "Access Denied"})
            return Resp(200, {"access_token": "tok", "expires_in": 3600})
    s = Throttled([Resp(200, {"data": []})])
    c = ZohoCRM("https://accounts.zohocloud.ca", "https://www.zohoapis.ca", "id", "secret", "refresh",
                session=s, sleep=lambda x: None)
    c.find_candidates({"domain_core": "x"})
    assert s.token_calls == 2
