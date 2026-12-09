"""Human-readable result text, shared by the CLI and the chat bot."""
from __future__ import annotations

from .models import RunResult

ICONS = {
    "created": "NEW", "updated": "UPDATED", "unchanged": "NO CHANGE",
    "review": "NEEDS REVIEW", "failed": "FAILED", "not_found": "NOT FOUND",
}


def format_result(r: RunResult) -> str:
    lines = [f"[{ICONS.get(r.action, r.action.upper())}] {r.company_name or r.query}", r.message]
    if r.owner:
        lines.append(f"Owner: {r.owner}")
    if r.record_url:
        lines.append(f"Record: {r.record_url}")
    retried = {k: v for k, v in r.attempts.items() if v > 1}
    if retried:
        lines.append("Retried: " + ", ".join(f"{k} ({v} attempts)" for k, v in retried.items()))
    lines.append(f"Run ID: {r.run_id}")
    return "\n".join(lines)
