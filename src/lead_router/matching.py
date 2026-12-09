"""Duplicate check: decide match / no match / review for one research result.

Rules, in order (first that applies wins for each candidate):
  1. Same website domain                          -> MATCH
  2. Same phone and name score >= 70              -> MATCH
  3. Same name after cleaning, and no conflicting
     website (one side has none)                  -> MATCH
  4. Same name after cleaning, different websites -> REVIEW  (branch? franchise?)
  5. Similar name (sort >= 85 or set >= 90)       -> REVIEW
  6. Same phone, different name                   -> REVIEW
  7. Otherwise                                    -> no match

Across candidates: exactly one MATCH -> update it. More than one MATCH, or
any REVIEW and no MATCH -> REVIEW (never merge automatically). Nothing -> create.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional

from rapidfuzz import fuzz

from .models import Candidate, CompanyResearch, Decision, MatchResult
from .normalize import clean_name, domain_of, normalize_phone

SIMILAR_SORT = 85
SIMILAR_SET = 90
PHONE_NAME_MIN = 70

# Words too common to find candidates with (they still count in the score).
GENERIC_WORDS = {
    "and", "the", "company", "group", "services", "service", "solutions", "canada",
    "canadian", "international", "holdings", "enterprises", "foundation", "association",
    "centre", "center", "store", "shop", "restaurant", "inc", "ltd", "corp",
}


def name_scores(a: str, b: str):
    ca, cb = clean_name(a), clean_name(b)
    if not ca or not cb:
        return ca, cb, 0.0, 0.0
    return ca, cb, float(fuzz.token_sort_ratio(ca, cb)), float(fuzz.token_set_ratio(ca, cb))


def judge(research: CompanyResearch, rec: Dict, default_region: str = "CA") -> Candidate:
    """Compare one CRM record (dict with id, Account_Name, Website, Phone)."""
    name = rec.get("Account_Name") or ""
    website = rec.get("Website")
    phone = rec.get("Phone")
    rd, cd = research.domain, domain_of(website)
    rp, cp = research.phone, normalize_phone(phone, default_region)
    ca, cb, sort_s, set_s = name_scores(research.company_name, name)

    c = Candidate(
        record_id=str(rec["id"]), name=name, website=website, phone=phone,
        name_score=sort_s,
        same_domain=bool(rd and cd and rd == cd),
        same_phone=bool(rp and cp and rp == cp),
    )
    same_name = bool(ca and ca == cb)
    domains_conflict = bool(rd and cd and rd != cd)

    if c.same_domain:
        c.verdict, c.reason = Decision.MATCH, f"same website domain ({rd})"
    elif c.same_phone and sort_s >= PHONE_NAME_MIN:
        c.verdict, c.reason = Decision.MATCH, f"same phone and similar name ({sort_s:.0f})"
    elif same_name and not domains_conflict:
        c.verdict, c.reason = Decision.MATCH, f"same name after removing legal suffixes ('{ca}')"
    elif same_name and domains_conflict:
        c.verdict, c.reason = Decision.REVIEW, f"same name but different websites ({rd} vs {cd})"
    elif sort_s >= SIMILAR_SORT or set_s >= SIMILAR_SET:
        c.verdict = Decision.REVIEW
        extra = f", different websites ({rd} vs {cd})" if domains_conflict else ""
        how = "one name contains the other" if set_s >= 99 and sort_s < 99 else f"similar name (score {max(sort_s, set_s):.0f})"
        c.reason = f"{how}{extra}"
    elif c.same_phone:
        c.verdict, c.reason = Decision.REVIEW, "same phone number but a different name"
    else:
        c.verdict, c.reason = Decision.NO_MATCH, f"different (name score {sort_s:.0f})"
    return c


def decide(research: CompanyResearch, records: Iterable[Dict], default_region: str = "CA") -> MatchResult:
    seen = set()
    judged: List[Candidate] = []
    for rec in records:
        rid = str(rec.get("id"))
        if rid in seen:
            continue
        seen.add(rid)
        judged.append(judge(research, rec, default_region))

    interesting = [c for c in judged if c.verdict != Decision.NO_MATCH]
    interesting.sort(key=lambda c: (c.verdict != Decision.MATCH, -c.name_score))
    matches = [c for c in interesting if c.verdict == Decision.MATCH]
    reviews = [c for c in interesting if c.verdict == Decision.REVIEW]

    if len(matches) == 1:
        m = matches[0]
        return MatchResult(decision=Decision.MATCH, reason=m.reason, record_id=m.record_id, candidates=interesting)
    if len(matches) > 1:
        names = ", ".join(f"'{c.name}'" for c in matches)
        return MatchResult(
            decision=Decision.REVIEW,
            reason=f"{len(matches)} existing records match ({names}) - they may already be duplicates",
            candidates=interesting,
        )
    if reviews:
        r = reviews[0]
        return MatchResult(
            decision=Decision.REVIEW,
            reason=f"possible duplicate of '{r.name}': {r.reason}",
            record_id=r.record_id,
            candidates=interesting,
        )
    return MatchResult(decision=Decision.NO_MATCH, reason="no similar record in the CRM", candidates=[])


def search_terms(research: CompanyResearch) -> Dict[str, Optional[str]]:
    """Values used to pull candidate records from the CRM before scoring."""
    cleaned = clean_name(research.company_name)
    words = [w for w in cleaned.split() if len(w) > 2 and w not in GENERIC_WORDS]
    # first distinctive word + longest distinctive word, so "Cambridge Memorial
    # Hospital Foundation" also pulls "Cambridge Memorial Hospital"
    name_words = []
    for w in (words[:1] + sorted(words, key=len, reverse=True)[:1]):
        if w not in name_words:
            name_words.append(w)
    if not name_words and cleaned:
        name_words = [cleaned]
    digits = None
    if research.phone:
        d = "".join(ch for ch in research.phone if ch.isdigit())
        digits = d[-7:] if len(d) >= 7 else None
    domain_core = research.domain.split(".")[0] if research.domain else None
    return {"domain": research.domain, "domain_core": domain_core, "name_words": name_words, "phone_tail": digits}
