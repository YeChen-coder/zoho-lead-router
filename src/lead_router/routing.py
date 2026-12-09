"""Who owns a new record: a simple region rule read from routing.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .models import CompanyResearch

PROVINCE_CODES = {
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "NT": "Northwest Territories",
    "NU": "Nunavut", "ON": "Ontario", "PE": "Prince Edward Island", "QC": "Quebec",
    "SK": "Saskatchewan", "YT": "Yukon",
}


def load_rules(path: Path) -> Dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def region_name(region: Optional[str]) -> Optional[str]:
    if not region:
        return None
    r = region.strip()
    return PROVINCE_CODES.get(r.upper(), r)


def pick_owner(research: CompanyResearch, rules: Dict, users: List[Dict], fallback: Dict) -> Tuple[Dict, str]:
    """Return (user, reason). Rules match on country and/or province name;
    owners are named by full name or email so the config holds no IDs."""
    region = (region_name(research.region) or "").lower()
    country = (research.country or "").strip().lower()
    by_key = {}
    for u in users:
        for k in (u.get("full_name"), u.get("email")):
            if k:
                by_key[k.strip().lower()] = u

    for rule in rules.get("rules", []):
        regions = [region_name(x).lower() for x in rule.get("regions", [])]
        countries = [c.lower() for c in rule.get("countries", [])]
        if regions and region not in regions:
            continue
        if countries and country not in countries:
            continue
        user = by_key.get(str(rule.get("owner", "")).strip().lower())
        label = rule.get("name", "rule")
        if user:
            return user, f"rule '{label}'"
        return fallback, f"rule '{label}' names '{rule.get('owner')}', who is not an active CRM user yet - used fallback"
    default = by_key.get(str(rules.get("default_owner", "")).strip().lower())
    if default:
        return default, "default owner (no region rule matched)"
    return fallback, "fallback owner (no region rule matched)"
