"""Put the 'existing' records the demo needs into the CRM. Safe to run twice.

  Tim Hortons                  no website/phone, a note typed by a salesperson
                               -> 'Tim Hortons Inc.' should UPDATE it, keep the note
  Conestoga College            website set, phone empty, industry set by a person
                               -> 'conestogac.on.ca' should UPDATE (domain match)
  Cambridge Memorial Hospital  website cmh.org
                               -> 'Cambridge Memorial Hospital Foundation' should go to REVIEW
  Bingemans                    only a salesperson's note (used in the screen recording)
                               -> 'Bingemans' should UPDATE: fill website/phone/address, keep the note

    uv run python tools/seed_demo.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lead_router.config import Settings  # noqa: E402
from lead_router.zoho import ZohoCRM  # noqa: E402

SEEDS = [
    {"Account_Name": "Tim Hortons",
     "Description": "Existing customer since 2019. Talk to Priya before quoting anything."},
    {"Account_Name": "Conestoga College", "Website": "https://conestogac.on.ca", "Industry": "Education",
     "Description": "Wayfinding signs project, phase 2 under discussion."},
    {"Account_Name": "Cambridge Memorial Hospital", "Website": "https://cmh.org",
     "Billing_City": "Cambridge", "Billing_State": "Ontario", "Billing_Country": "Canada"},
    {"Account_Name": "Bingemans",
     "Description": "Asked for a quote on outdoor signs in spring."},
]


def main() -> None:
    s = Settings.load()
    crm = ZohoCRM(s.zoho_accounts_url, s.zoho_api_domain, s.zoho_client_id, s.zoho_client_secret, s.zoho_refresh_token)
    for seed in SEEDS:
        name = seed["Account_Name"]
        existing = crm._request(
            "POST", "/coql", "find seed",
            json={"select_query": f"select id, Account_Name from Accounts where Account_Name = '{name}' limit 5"},
        ).get("data", [])
        if existing:
            print(f"exists   {name} ({existing[0]['id']})")
            continue
        rid, _ = crm.create_account(seed)
        print(f"created  {name} ({rid})  {crm.record_url(rid)}")


if __name__ == "__main__":
    main()
