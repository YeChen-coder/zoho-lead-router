"""Command line entry point.

    lead-router run "Tim Hortons Inc."
    lead-router run timhortons.ca --simulate 503,503     # demo: two temporary errors, then success
    lead-router run "Some Co" --simulate fail            # demo: keeps failing -> failed list + alert
    lead-router retry-failed
    lead-router lists
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import Settings
from .formatting import format_result
from .pipeline import Pipeline
from .research import Researcher
from .routing import load_rules
from .store import RunStore
from .zoho import ZohoCRM


def _fault_plan(spec: str):
    if not spec:
        return []
    if spec == "fail":
        return [503] * 20
    return [int(x) for x in spec.split(",") if x.strip()]


def build(settings: Settings, simulate: str = "", verbose: bool = True) -> Pipeline:
    store = RunStore(settings.runs_dir, echo=verbose)
    crm = ZohoCRM(
        settings.zoho_accounts_url, settings.zoho_api_domain, settings.zoho_client_id,
        settings.zoho_client_secret, settings.zoho_refresh_token, fault_plan=_fault_plan(simulate),
        token_cache=settings.runs_dir / ".zoho_token.json",
    )
    researcher = Researcher(settings.gemini_api_key, settings.tavily_api_key, settings.gemini_model,
                            settings.default_phone_region, thinking_level=settings.gemini_thinking,
                            fallback_models=settings.gemini_fallback_models)
    return Pipeline(crm, researcher, store, load_rules(settings.routing_file), settings.default_phone_region)


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="lead-router")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="research one company and route it into Zoho CRM")
    r.add_argument("query", help="company name or website")
    r.add_argument("--simulate", default="", help="demo faults on CRM writes: '503,503' or 'fail'")
    r.add_argument("--json", action="store_true", help="print the full result as JSON")
    r.add_argument("--quiet", action="store_true", help="do not print step logs")
    sub.add_parser("retry-failed", help="re-run every open item on the failed list (safe to repeat)")
    sub.add_parser("lists", help="show the review list and open failures")
    args = p.parse_args(argv)

    settings = Settings.load()
    if args.cmd == "lists":
        store = RunStore(settings.runs_dir)
        print(f"Review list ({len(store.reviews())}):")
        for x in store.reviews():
            print(f"  {x['run_id']}  {x['company']}: {x['reason']}")
        print(f"Open failures ({len(store.open_failures())}):")
        for x in store.open_failures():
            print(f"  {x['run_id']}  {x['query']} at '{x['step']}': {x['error']}")
        return 0

    if args.cmd == "retry-failed":
        pipe = build(settings)
        results = pipe.retry_failed()
        if not results:
            print("No open failures.")
        for res in results:
            print(format_result(res) + "\n")
        return 0

    pipe = build(settings, simulate=args.simulate, verbose=not args.quiet)
    res = pipe.run(args.query)
    print(res.model_dump_json(indent=2) if args.json else format_result(res))
    return 1 if res.action == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
