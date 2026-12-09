"""One run: research -> duplicate check -> create / update / review -> owner -> note.

Every step is safe to repeat with the same run ID:
  - research is cached per run, so a retry does not search again;
  - the duplicate check runs again before any write, so a record created by an
    earlier half-finished attempt is found and updated, not created twice;
  - creates go through Upsert keyed on Website as a second guard;
  - the note title carries the run ID and is only added if missing;
  - a review task is only added if no open task with the same subject exists.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .matching import decide, search_terms
from .models import CompanyResearch, Decision, MatchResult, RunResult
from .normalize import display_phone
from .retry import PermanentError, RetriesExhausted
from .routing import pick_owner, region_name
from .store import RunStore, new_run_id

EMPTY = (None, "", "-None-")


def _pick(value: Optional[str], options: List[str]) -> Optional[str]:
    """Map a value onto a CRM picklist (case-insensitive), or None."""
    if not value:
        return None
    if not options:
        return value
    low = value.strip().lower()
    for o in options:
        if o.lower() == low:
            return o
    return None


class Pipeline:
    def __init__(self, crm, researcher, store: RunStore, rules: Dict, default_region: str = "CA"):
        self.crm = crm
        self.researcher = researcher
        self.store = store
        self.rules = rules
        self.default_region = default_region
        self._run_id = ""
        self._attempts: Dict[str, int] = {}
        for client in (crm, researcher):
            if hasattr(client, "on_retry"):
                client.on_retry = self._on_retry

    def _on_retry(self, what: str, attempt: int, delay: float, err: Exception) -> None:
        self._attempts[what] = attempt + 1
        self.store.log(self._run_id, "retry", step=what, attempt=attempt, wait_s=round(delay, 1), error=str(err))

    # ---- field mapping ----------------------------------------------------------
    def desired_fields(self, r: CompanyResearch) -> Dict[str, str]:
        desc = r.description or ""
        if r.industry and not r.industry_crm:
            desc = (desc + f" Industry: {r.industry}.").strip()
        fields = {
            "Account_Name": r.company_name,
            "Website": r.website,
            "Phone": display_phone(r.phone),
            "Billing_Street": r.street,
            "Billing_City": r.city,
            "Billing_State": _pick(region_name(r.region), self.crm.picklist("Billing_State")),
            "Billing_Code": r.postal_code,
            "Billing_Country": _pick(r.country, self.crm.picklist("Billing_Country")),
            "Industry": r.industry_crm,
            "Description": desc or None,
        }
        return {k: v for k, v in fields.items() if v not in EMPTY}

    @staticmethod
    def fill_empty(current: Dict, desired: Dict) -> Tuple[Dict, List[str], List[str]]:
        """Only fill fields that are empty in the CRM. A value a person typed is
        never overwritten; it is reported as 'kept' instead."""
        updates, filled, kept = {}, [], []
        for k, v in desired.items():
            if k == "Account_Name":
                continue
            cur = current.get(k)
            if cur in EMPTY:
                updates[k] = v
                filled.append(k)
            elif str(cur).strip() != str(v).strip():
                kept.append(k)
        return updates, filled, kept

    # ---- note / task text -------------------------------------------------------
    @staticmethod
    def note_text(run_id: str, r: CompanyResearch, m: MatchResult, filled: List[str], kept: List[str]) -> str:
        lines = [
            f"Run: {run_id}",
            f"Input: {r.query}",
            f"Decision: {m.decision.value} - {m.reason}",
            f"Confidence: {r.confidence}",
        ]
        if r.description:
            lines.append(f"Summary: {r.description}")
        if r.industry:
            lines.append(f"Industry: {r.industry}")
        if filled:
            lines.append("Filled empty fields: " + ", ".join(filled))
        if kept:
            lines.append("Kept existing values (not overwritten): " + ", ".join(kept))
        lines.append("Sources:")
        lines += [f"- {s.title} {s.url}".strip() for s in r.sources]
        return "\n".join(lines)

    def review_text(self, run_id: str, r: CompanyResearch, m: MatchResult) -> str:
        lines = [
            f"The lead router did not merge this automatically: {m.reason}.",
            "",
            f"Researched: {r.company_name} | {r.website or 'no website'} | {display_phone(r.phone) or 'no phone'} | "
            f"{', '.join(x for x in [r.city, r.region, r.country] if x) or 'no location'}",
            "",
            "Existing records to compare:",
        ]
        for c in m.candidates:
            lines.append(f"- {c.name} | {c.website or 'no website'} | {c.reason} | {self.crm.record_url(c.record_id)}")
        lines += ["", "If it is the same company, update the existing record; if not, create a new one.",
                  "Sources: " + " ".join(s.url for s in r.sources), f"Run: {run_id}"]
        return "\n".join(lines)

    # ---- the run ------------------------------------------------------------------
    def run(self, query: str, run_id: Optional[str] = None) -> RunResult:
        run_id = run_id or new_run_id()
        self._run_id, self._attempts = run_id, {}
        step = "research"
        log = lambda event, **kw: self.store.log(run_id, event, **kw)  # noqa: E731
        log("start", query=query)
        try:
            cached = self.store.load_research(run_id)
            if cached:
                research = CompanyResearch.model_validate(cached)
                log("research_reused", company=research.company_name)
            else:
                research = self.researcher.research(query, self.crm.picklist("Industry"))
                self.store.save_research(run_id, research.model_dump())
            log("researched", company=research.company_name, website=research.website, phone=research.phone,
                city=research.city, region=research.region, confidence=research.confidence,
                sources=len(research.sources))
            if not research.found:
                msg = f"Could not clearly identify a company from '{query}'. Try adding the city or website."
                log("not_found")
                return RunResult(run_id=run_id, query=query, action="not_found", message=msg,
                                 company_name=research.company_name, attempts=self._attempts)

            step = "duplicate check"
            records = self.crm.find_candidates(search_terms(research))
            match = decide(research, records, self.default_region)
            log("decided", decision=match.decision.value, reason=match.reason, candidates=len(match.candidates))

            step = "owner"
            fallback = self.crm.current_user()
            owner, owner_reason = pick_owner(research, self.rules, self.crm.users(), fallback)
            log("owner_rule", owner=owner.get("full_name"), reason=owner_reason)

            if match.decision == Decision.REVIEW:
                step = "review task"
                subject = f"Check possible duplicate: {research.company_name}"
                if self.crm.open_task_exists(subject):
                    log("review_task_exists", subject=subject)
                else:
                    self.crm.create_task(subject, self.review_text(run_id, research, match), owner.get("id"), match.record_id)
                    log("review_task_created", subject=subject, owner=owner.get("full_name"))
                self.store.add_review(run_id, query, company=research.company_name, reason=match.reason,
                                      candidates=[c.model_dump() for c in match.candidates])
                return RunResult(
                    run_id=run_id, query=query, action="review", company_name=research.company_name,
                    message=f"Not merged automatically - {match.reason}. A review task was given to {owner.get('full_name')}.",
                    record_id=match.record_id,
                    record_url=self.crm.record_url(match.record_id) if match.record_id else None,
                    owner=owner.get("full_name"), match=match, attempts=self._attempts,
                )

            desired = self.desired_fields(research)
            if match.decision == Decision.MATCH:
                step = "update"
                record_id = match.record_id
                current = self.crm.get_account(record_id)
                updates, filled, kept = self.fill_empty(current, desired)
                if updates:
                    self.crm.update_account(record_id, updates)
                    action = "updated"
                else:
                    action = "unchanged"
                log(action, record_id=record_id, filled=filled, kept=kept)
                owner_name = (current.get("Owner") or {}).get("name") or owner.get("full_name")
            else:
                step = "create"
                data = dict(desired, Owner={"id": owner.get("id")})
                record_id, how = self.crm.create_account(data)
                filled, kept = [k for k in desired if k != "Account_Name"], []
                action = "created" if how == "insert" else "updated"
                log("created" if how == "insert" else "upsert_matched_existing", record_id=record_id)
                owner_name = owner.get("full_name")

            step = "note"
            title = f"AI research {run_id}"
            if title in self.crm.note_titles(record_id):
                log("note_exists", title=title)
            else:
                self.crm.add_note(record_id, title, self.note_text(run_id, research, match, filled, kept))
                log("note_added", title=title)

            if action == "created":
                msg = f"Created '{research.company_name}' and assigned it to {owner_name} ({owner_reason})."
            elif action == "updated":
                msg = f"Updated existing record '{research.company_name}' ({match.reason}). Filled: {', '.join(filled) or 'nothing'}."
                if kept:
                    msg += f" Kept your team's values for: {', '.join(kept)}."
            else:
                msg = f"'{research.company_name}' already exists and has nothing empty to fill ({match.reason}). Added a research note."
            log("done", action=action)
            return RunResult(
                run_id=run_id, query=query, action=action, message=msg, record_id=record_id,
                record_url=self.crm.record_url(record_id), company_name=research.company_name,
                owner=owner_name, filled_fields=filled, kept_fields=kept, match=match, attempts=self._attempts,
            )
        except (RetriesExhausted, PermanentError) as e:
            return self._failed(run_id, query, step, str(e))
        except Exception as e:  # unexpected: still recorded, alerted and retryable
            return self._failed(run_id, query, step, f"{type(e).__name__}: {e}")

    def _failed(self, run_id: str, query: str, step: str, error: str) -> RunResult:
        self.store.log(run_id, "failed", step=step, error=error)
        self.store.add_failed(run_id, query, step, error)
        return RunResult(
            run_id=run_id, query=query, action="failed", error=error, attempts=self._attempts,
            message=f"Failed at '{step}': {error}. Saved to the failed list; run 'retry-failed' to try again safely.",
        )

    def retry_failed(self) -> List[RunResult]:
        results = []
        for item in self.store.open_failures():
            res = self.run(item["query"], run_id=item["run_id"])
            if res.action != "failed":
                self.store.mark_resolved(item["run_id"])
            results.append(res)
        return results
