"""Zoho Catalyst Advanced I/O function: the HTTP front door for the Cliq bot.

POST /run  {"query": "Tim Hortons Inc.", "requested_by": "rep@company.com"}
           header X-Router-Key: <shared secret>
-> 200 {"text": "<reply for the chat>", "result": {...}}

GET  /     health check (no secret needed, reveals nothing)

Runs the same pipeline as the CLI. Differences in the cloud:
  - settings come from the function's environment variables;
  - run files live in /tmp (short-lived), so the durable failed list is a CRM
    task "Lead router failed: ..." given to the person who connected the app;
  - Advanced I/O functions stop at 30 seconds. The pipeline is built once per
    instance and the health check builds it too, so calling GET / before a demo
    loads the AI and search libraries ahead of the first real request;
  - each reply carries "timings" (seconds per step) to spot slow steps.
"""
import hmac
import logging
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("ROUTING_FILE", str(HERE / "routing.json"))
os.environ.setdefault("RUNS_DIR", "/tmp/lead-router")

logger = logging.getLogger()
_pipe = None
_timings = {}


def _timed(obj, name, key):
    fn = getattr(obj, name)

    def wrapper(*args, **kwargs):
        start = time.time()
        try:
            return fn(*args, **kwargs)
        finally:
            _timings[key] = round(_timings.get(key, 0) + time.time() - start, 2)
    setattr(obj, name, wrapper)


def _get_pipe():
    """Build the pipeline once per instance (imports google-genai, tavily, clients)."""
    global _pipe
    if _pipe is None:
        from lead_router.cli import build
        from lead_router.config import Settings

        _pipe = build(Settings.load(), verbose=False)
        _pipe.store.alert_hook = _alert_to_crm(_pipe.crm)
        _timed(_pipe.researcher, "gather", "web_search")
        _timed(_pipe.researcher, "_extract", "ai_extraction")
        _timed(_pipe.crm, "_access_token", "zoho_token")
        _timed(_pipe.crm, "_request", "zoho_api")
    return _pipe


def _reply(make_response, jsonify, status, payload):
    return make_response(jsonify(payload), status)


def _alert_to_crm(crm):
    """Failed runs become a CRM task, so the list survives the function."""
    def send(message: str) -> None:
        owner = crm.current_user()
        subject = "Lead router failed: " + message.split("for '", 1)[-1].split("'", 1)[0][:80]
        if not crm.open_task_exists(subject):
            crm.create_task(subject, message + "\n\nSend the same company to the bot again; the run is safe to repeat.",
                            owner.get("id"), None)
    return send


def handler(request):
    from flask import jsonify, make_response

    if request.path in ("", "/") and request.method == "GET":
        try:
            _get_pipe()  # warm-up: load libraries now, not during the first chat message
        except Exception as e:  # missing settings should not hide the health answer
            logger.warning("warm-up failed: %s", e)
        return _reply(make_response, jsonify, 200, {"status": "ok", "service": "lead-router"})

    if request.path.rstrip("/") != "/run" or request.method != "POST":
        return _reply(make_response, jsonify, 404, {"error": "not found"})

    expected = os.getenv("ROUTER_SHARED_SECRET", "")
    given = request.headers.get("X-Router-Key", "")
    if not expected or not hmac.compare_digest(expected, given):
        return _reply(make_response, jsonify, 401, {"error": "unauthorized"})

    body = request.get_json(silent=True) or {}
    query = str(body.get("query", "")).strip()[:200]
    if not query:
        return _reply(make_response, jsonify, 400, {"text": "Send a company name or website."})

    from lead_router.formatting import format_result

    start = time.time()
    pipe = _get_pipe()
    _timings.clear()
    result = pipe.run(query)
    timings = dict(_timings, total=round(time.time() - start, 2))
    logger.info("lead-router run %s %s action=%s by=%s timings=%s", result.run_id, query, result.action,
                body.get("requested_by"), timings)
    return _reply(make_response, jsonify, 200, {"text": format_result(result), "result": result.model_dump(mode="json"),
                                                "timings": timings})
