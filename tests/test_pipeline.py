import json

import pytest

from lead_router.pipeline import Pipeline
from lead_router.store import RunStore

from fakes import FakeCRM, FakeResearcher, company

RULES = {
    "rules": [
        {"name": "Ontario", "countries": ["Canada"], "regions": ["ON"], "owner": "Ontario Rep"},
        {"name": "Rest of Canada", "countries": ["Canada"], "owner": "Canada Rep"},
    ],
    "default_owner": "",
}


@pytest.fixture
def store(tmp_path):
    return RunStore(tmp_path)


def make(crm, answers, store):
    return Pipeline(crm, FakeResearcher(answers), store, RULES)


def test_new_company_is_created_with_owner_and_note(store):
    crm = FakeCRM()
    r = company("Kitchener Signs", "Kitchener Signs Ltd.", website="https://kitchenersigns.ca",
                phone="519-745-0000", city="Kitchener", region="Ontario")
    res = make(crm, {"Kitchener Signs": r}, store).run("Kitchener Signs")
    assert res.action == "created"
    rec = crm.records[res.record_id]
    assert rec["Owner"] == {"id": "u2"}  # Ontario rule
    assert rec["Billing_State"] == "Ontario" and rec["Billing_Country"] == "Canada"
    assert len(crm.notes[res.record_id]) == 1


def test_update_fills_only_empty_fields(store):
    crm = FakeCRM([{"id": "1", "Account_Name": "Tim Hortons", "Website": None, "Phone": None,
                    "Description": "Key account - call Maria first", "Owner": {"id": "u3", "name": "Canada Rep"}}])
    r = company("Tim Hortons Inc.", "Tim Hortons Inc.", website="https://timhortons.ca",
                phone="905-845-6511", city="Oakville", region="Ontario")
    res = make(crm, {"Tim Hortons Inc.": r}, store).run("Tim Hortons Inc.")
    assert res.action == "updated" and res.record_id == "1"
    rec = crm.records["1"]
    assert rec["Website"] == "https://timhortons.ca"
    assert rec["Description"] == "Key account - call Maria first"  # person's text kept
    assert rec["Account_Name"] == "Tim Hortons"  # name never renamed
    assert "Description" in res.kept_fields
    assert res.owner == "Canada Rep"  # existing owner kept on update
    assert len(crm.records) == 1


def test_uncertain_match_goes_to_review_and_writes_no_account(store):
    crm = FakeCRM([{"id": "1", "Account_Name": "Cambridge Memorial Hospital", "Website": "https://cmh.org"}])
    r = company("CMH Foundation", "Cambridge Memorial Hospital Foundation", website="https://cmhf.ca",
                region="Ontario")
    pipe = make(crm, {"CMH Foundation": r}, store)
    res = pipe.run("CMH Foundation")
    assert res.action == "review"
    assert len(crm.records) == 1
    assert len(crm.tasks) == 1 and crm.tasks[0]["owner"] == "u2"
    assert len(store.reviews()) == 1
    # running it again does not add a second open task
    pipe.run("CMH Foundation")
    assert len(crm.tasks) == 1


def test_temporary_errors_are_retried(store):
    crm = FakeCRM(fail_writes=2)
    r = company("Acme", "Acme Inc.", website="https://acme.ca", region="Quebec")
    res = make(crm, {"Acme": r}, store).run("Acme")
    assert res.action == "created"
    assert res.attempts.get("create account") == 3
    assert crm.records[res.record_id]["Owner"] == {"id": "u3"}  # Rest of Canada
    retries = [e for e in store.events(res.run_id) if e["event"] == "retry"]
    assert len(retries) == 2


def test_permanent_failure_goes_to_failed_list_then_retry_is_safe(store):
    crm = FakeCRM(fail_writes=99)
    r = company("Acme", "Acme Inc.", website="https://acme.ca", region="Ontario")
    researcher = FakeResearcher({"Acme": r})
    pipe = Pipeline(crm, researcher, store, RULES)
    res = pipe.run("Acme")
    assert res.action == "failed"
    assert len(store.open_failures()) == 1
    alerts = (store.base / "alerts.jsonl").read_text(encoding="utf-8")
    assert res.run_id in alerts

    crm.fail_writes = 0
    again = pipe.retry_failed()
    assert again[0].action == "created" and again[0].run_id == res.run_id
    assert researcher.calls == 1  # research reused from cache
    assert store.open_failures() == []
    # retrying a finished run again creates nothing new
    pipe.run("Acme", run_id=res.run_id)
    assert len(crm.records) == 1
    assert len(crm.notes[again[0].record_id]) == 1


def test_half_finished_run_does_not_duplicate(store):
    """Create succeeded but the note failed: the retry finds the record."""
    crm = FakeCRM()
    r = company("Acme", "Acme Inc.", website="https://acme.ca", region="Ontario")
    pipe = make(crm, {"Acme": r}, store)
    original_add_note = crm.add_note
    crm.add_note = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network down"))
    res = pipe.run("Acme")
    assert res.action == "failed" and len(crm.records) == 1
    crm.add_note = original_add_note
    res2 = pipe.retry_failed()[0]
    assert res2.action in ("unchanged", "updated")
    assert len(crm.records) == 1
    assert len(crm.notes[res2.record_id]) == 1
