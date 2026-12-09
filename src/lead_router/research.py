"""AI web research: Tavily finds pages, Gemini reads them and returns strict JSON.

The model may only use the numbered sources we give it; every URL it cites is
checked against that list, the phone is validated, the website is normalised.
"""
from __future__ import annotations

import json
from typing import Sequence, Callable, Dict, List, Optional

from pydantic import ValidationError

from .models import CompanyResearch, LLMResearch, Source
from .normalize import clean_website, domain_of, looks_like_domain, normalize_phone
from .retry import PermanentError, TemporaryError, with_retry

PROMPT = """You are a sales research assistant. Identify the company the user typed
and fill in the JSON fields using ONLY the numbered sources below.

Rules:
- Use only facts stated in the sources. If a field is not in the sources, use null.
- "website" is the company's own site. Never a directory, review site, map,
  news article or social media page.
- If the sources describe several different companies with this name, pick the
  one that best matches the user's text; if you cannot tell, set found=false.
- Prefer the head office / main location in Canada when there are many locations.
- "industry_crm" must be exactly one of the allowed values, or null.
- "description": one or two plain sentences, no marketing language.
- "source_ids": the numbers of the sources you actually used.
- confidence: high = official site found and facts agree; medium = some facts
  only from third-party pages; low = unsure.

User typed: {query}

Allowed industry_crm values: {industries}

Sources:
{sources}
"""


def _classify_genai_error(e: Exception) -> Exception:
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    try:
        code = int(code) if code is not None else None
    except (TypeError, ValueError):
        code = None
    if code in (408, 429) or (code is not None and code >= 500):
        return TemporaryError(f"Gemini HTTP {code}", status=code)
    if code is None and any(k in str(e).lower() for k in ("timed out", "timeout", "connection", "temporar")):
        return TemporaryError(f"Gemini: {e}")
    return PermanentError(f"Gemini error: {e}")


class Researcher:
    def __init__(
        self,
        gemini_api_key: str,
        tavily_api_key: str,
        model: str = "gemini-3.5-flash",
        default_region: str = "CA",
        on_retry: Optional[Callable] = None,
        thinking_level: str = "low",
        gemini_timeout_s: float = 12.0,
        fallback_models: Sequence[str] = (),
    ):
        from google import genai  # imported here so tests do not need the SDKs
        from tavily import TavilyClient

        # One attempt per call with a hard time limit: our own with_retry decides when to
        # try again, so a slow Gemini answer cannot stall a chat reply for a minute.
        self.gemini = genai.Client(
            api_key=gemini_api_key,
            http_options={"timeout": int(gemini_timeout_s * 1000), "retry_options": {"attempts": 1}},
        )
        self.tavily = TavilyClient(api_key=tavily_api_key)
        self.model = model
        self._models = [model] + [m for m in fallback_models if m and m != model]
        self.thinking_level = thinking_level
        self.default_region = default_region
        self.on_retry = on_retry

    # ---- web search -----------------------------------------------------------
    def _search(self, query: str) -> List[Dict]:
        def once():
            try:
                return self.tavily.search(query, max_results=5, search_depth="basic").get("results", [])
            except Exception as e:  # tavily raises plain exceptions; treat network/rate issues as temporary
                msg = str(e).lower()
                if any(k in msg for k in ("429", "rate", "timeout", "temporar", "502", "503", "504", "connection")):
                    raise TemporaryError(f"Tavily: {e}")
                raise PermanentError(f"Tavily: {e}")

        return with_retry(once, "web search", on_retry=self.on_retry)

    def gather(self, query: str) -> List[Dict]:
        q = query.strip()
        if looks_like_domain(q):
            searches = [f"{domain_of(q)} company", f"site:{domain_of(q)} contact address phone"]
        else:
            searches = [f"{q} official website", f"{q} head office address phone"]
        seen, results = set(), []
        for s in searches:
            for r in self._search(s):
                url = r.get("url")
                if url and url not in seen:
                    seen.add(url)
                    results.append({"url": url, "title": r.get("title", ""), "content": (r.get("content") or "")[:1500]})
        return results[:10]

    # ---- extraction -----------------------------------------------------------
    def _extract(self, query: str, sources: List[Dict], industries: List[str]) -> LLMResearch:
        listing = "\n\n".join(
            f"[{i}] {s['title']}\nURL: {s['url']}\n{s['content']}" for i, s in enumerate(sources, 1)
        )
        prompt = PROMPT.format(query=query, industries=json.dumps(industries) if industries else "[]", sources=listing)

        def once() -> LLMResearch:
            model = self._models[0]
            try:
                resp = self.gemini.models.generate_content(
                    model=model,
                    contents=prompt,
                    config={
                        "response_mime_type": "application/json",
                        "response_schema": LLMResearch,
                        "temperature": 0,
                        # Extraction from given sources needs little reasoning; "low" keeps
                        # answers the same in tests but cuts the call from ~8 s to ~1.5 s,
                        # which matters because chat bots wait only a short time for a reply.
                        "thinking_config": {"thinking_level": self.thinking_level},
                    },
                )
            except Exception as e:
                err = _classify_genai_error(e)
                # Free-tier quotas are per model and per day. When one model is used up,
                # move to the next model at once instead of waiting hours for a reset.
                if getattr(err, "status", None) == 429 and "PerDay" in str(e) and len(self._models) > 1:
                    self._models.pop(0)
                    raise TemporaryError(f"{model} daily quota used up, switching to {self._models[0]}",
                                         retry_after=0, status=429)
                raise err
            try:
                return LLMResearch.model_validate_json(resp.text or "")
            except ValidationError as e:
                # malformed JSON is worth one more try
                raise TemporaryError(f"model returned invalid JSON: {e.errors()[:1]}")

        return with_retry(once, "AI extraction", max_attempts=3, on_retry=self.on_retry)

    def research(self, query: str, industries: Optional[List[str]] = None) -> CompanyResearch:
        sources = self.gather(query)
        if not sources:
            return CompanyResearch(query=query, found=False, company_name=query.strip(), confidence="low")
        raw = self._extract(query, sources, industries or [])
        return validate(query, raw, sources, industries or [], self.default_region)


def validate(query: str, raw: LLMResearch, sources: List[Dict], industries: List[str], default_region: str) -> CompanyResearch:
    """Turn the model's answer into a trusted CompanyResearch: drop anything
    that does not check out instead of passing it on to the CRM."""
    cited = []
    for i in raw.source_ids:
        if 1 <= i <= len(sources):
            s = sources[i - 1]
            cited.append(Source(url=s["url"], title=s.get("title", "")))
    website = clean_website(raw.website)
    industry_crm = raw.industry_crm if raw.industry_crm in industries else None
    return CompanyResearch(
        query=query,
        found=raw.found and bool(cited),
        company_name=raw.company_name or query,
        website=website,
        domain=domain_of(website),
        phone=normalize_phone(raw.phone, default_region),
        street=raw.street,
        city=raw.city,
        region=raw.region,
        postal_code=raw.postal_code,
        country=raw.country,
        industry=raw.industry,
        industry_crm=industry_crm,
        description=raw.description,
        sources=cited,
        confidence=raw.confidence if cited else "low",
    )
