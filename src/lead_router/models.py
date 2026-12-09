"""Data shapes shared by every step, validated with Pydantic."""
from __future__ import annotations

from enum import Enum
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class Source(BaseModel):
    url: str
    title: str = ""


class LLMResearch(BaseModel):
    """What the model must return. Kept to simple types so Gemini's
    structured-output schema accepts it; stricter checks happen in
    CompanyResearch below."""

    found: bool = Field(description="False if the sources do not clearly identify one company")
    company_name: str = Field(description="Company name as the company writes it")
    website: Optional[str] = Field(None, description="The company's own website (not a directory, map or social page)")
    phone: Optional[str] = Field(None, description="Main phone number")
    street: Optional[str] = None
    city: Optional[str] = None
    region: Optional[str] = Field(None, description="Province or state, full English name, e.g. Ontario")
    postal_code: Optional[str] = None
    country: Optional[str] = Field(None, description="Country, full English name, e.g. Canada")
    industry: Optional[str] = Field(None, description="Short industry label in plain words, e.g. Coffee shop chain")
    industry_crm: Optional[str] = Field(None, description="One value from the allowed CRM industry list, or null if none fits")
    description: Optional[str] = Field(None, description="One or two plain sentences on what the company does")
    source_ids: List[int] = Field(description="Numbers of the sources the facts came from")
    confidence: Literal["high", "medium", "low"]


class CompanyResearch(BaseModel):
    """Validated research result used by the rest of the pipeline."""

    query: str
    found: bool
    company_name: str
    website: Optional[str] = None
    domain: Optional[str] = None
    phone: Optional[str] = None  # E.164, e.g. +14165551234
    street: Optional[str] = None
    city: Optional[str] = None
    region: Optional[str] = None
    postal_code: Optional[str] = None
    country: Optional[str] = None
    industry: Optional[str] = None
    industry_crm: Optional[str] = None
    description: Optional[str] = None
    sources: List[Source] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "low"

    @field_validator("company_name")
    @classmethod
    def _name_not_blank(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("company_name is empty")
        return v

    @field_validator("description")
    @classmethod
    def _short_description(cls, v: Optional[str]) -> Optional[str]:
        if v and len(v) > 500:
            v = v[:497].rstrip() + "..."
        return v


class Decision(str, Enum):
    MATCH = "match"      # clear match -> update
    NO_MATCH = "no_match"  # nothing similar -> create
    REVIEW = "review"    # uncertain -> a person decides, never auto-merge


class Candidate(BaseModel):
    """An existing CRM record compared with the research result."""

    record_id: str
    name: str
    website: Optional[str] = None
    phone: Optional[str] = None
    name_score: float = 0.0
    same_domain: bool = False
    same_phone: bool = False
    verdict: Decision = Decision.NO_MATCH
    reason: str = ""


class MatchResult(BaseModel):
    decision: Decision
    reason: str
    record_id: Optional[str] = None
    candidates: List[Candidate] = Field(default_factory=list)


class RunResult(BaseModel):
    run_id: str
    query: str
    action: Literal["created", "updated", "unchanged", "review", "failed", "not_found"]
    message: str
    record_id: Optional[str] = None
    record_url: Optional[str] = None
    company_name: Optional[str] = None
    owner: Optional[str] = None
    filled_fields: List[str] = Field(default_factory=list)
    kept_fields: List[str] = Field(default_factory=list)
    match: Optional[MatchResult] = None
    attempts: Dict[str, int] = Field(default_factory=dict)
    error: Optional[str] = None
