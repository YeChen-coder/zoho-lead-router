"""Run log, review list, failed list and research cache as JSON-lines files.

Every event carries the run ID, so one run can be followed from input to result.
"""
from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


class RunStore:
    def __init__(self, base: Path, alert: Optional[Callable[[str], None]] = None, echo: bool = False):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)
        (self.base / "cache").mkdir(exist_ok=True)
        self.alert_hook = alert
        self.echo = echo

    def _append(self, name: str, row: Dict) -> None:
        with open(self.base / name, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    def _read(self, name: str) -> List[Dict]:
        p = self.base / name
        if not p.exists():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    # ---- log ----------------------------------------------------------------
    def log(self, run_id: str, event: str, **data) -> None:
        row = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "run_id": run_id, "event": event, **data}
        self._append("runs.jsonl", row)
        if self.echo:
            detail = " ".join(f"{k}={v}" for k, v in data.items() if k not in ("research",))
            print(f"  [{run_id}] {event} {detail}", file=sys.stderr)

    def events(self, run_id: str) -> List[Dict]:
        return [r for r in self._read("runs.jsonl") if r.get("run_id") == run_id]

    # ---- review / failed lists ------------------------------------------------
    def add_review(self, run_id: str, query: str, **data) -> None:
        self._append("review.jsonl", {"run_id": run_id, "query": query, **data})

    def add_failed(self, run_id: str, query: str, step: str, error: str) -> None:
        self._append("failed.jsonl", {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "run_id": run_id, "query": query, "step": step, "error": error, "resolved": False,
        })
        self.alert(f"Lead router run {run_id} failed at '{step}' for '{query}': {error}")

    def mark_resolved(self, run_id: str) -> None:
        rows = self._read("failed.jsonl")
        for r in rows:
            if r["run_id"] == run_id:
                r["resolved"] = True
        (self.base / "failed.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
        )

    def open_failures(self) -> List[Dict]:
        latest: Dict[str, Dict] = {}
        for r in self._read("failed.jsonl"):
            latest[r["run_id"]] = r
        return [r for r in latest.values() if not r.get("resolved")]

    def reviews(self) -> List[Dict]:
        return self._read("review.jsonl")

    def alert(self, message: str) -> None:
        print(f"ALERT: {message}", file=sys.stderr)
        self._append("alerts.jsonl", {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "message": message})
        if self.alert_hook:
            try:
                self.alert_hook(message)
            except Exception as e:  # an alert channel failing must not hide the original failure
                print(f"(alert hook failed: {e})", file=sys.stderr)

    # ---- research cache: a retry reuses the same research, no new API spend ----
    def save_research(self, run_id: str, data: Dict) -> None:
        (self.base / "cache" / f"{run_id}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def load_research(self, run_id: str) -> Optional[Dict]:
        p = self.base / "cache" / f"{run_id}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
