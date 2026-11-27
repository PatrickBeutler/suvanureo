"""Typed contracts for the V9 editorial pipeline."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SourceRef(BaseModel):
    segment_id: str
    quote: str
    start: int
    end: int


class Segment(BaseModel):
    segment_id: str
    kind: Literal[
        "rubrum",
        "facts",
        "considerations",
        "dispositive",
        "unclassified",
    ]
    number: str = ""
    text: str
    start: int
    end: int


class Unit(BaseModel):
    unit_id: str
    kind: str
    source_refs: list[SourceRef]
    speaker: str = "unknown"
    court_treatment: str = "unspecified"
    qualifier_refs: list[str] = Field(default_factory=list)
    legal_provisions: list[str] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)
    text: str = ""
    annotation_status: str = "automatic_unreviewed"


class ReferenceRecord(BaseModel):
    case_id: str
    export_id: str
    source_language: str
    source_sha256: str
    docket: str = ""
    author: str = ""
    legal_domains: list[str] = Field(default_factory=list)
    legal_questions: list[str] = Field(default_factory=list)
    legal_provisions: list[str] = Field(default_factory=list)
    selected_units: list[dict[str, Any]] = Field(default_factory=list)
    omitted_topics: list[dict[str, Any]] = Field(default_factory=list)
    reference_de: str = ""
    reference_fr: str = ""
    editorial_profile: str = ""
    annotation_status: str = "automatic_unreviewed"
    split: str = "train"


class RetrievalHit(BaseModel):
    case_id: str
    export_id: str
    score: float
    reasons: list[str] = Field(default_factory=list)
    legal_provisions: list[str] = Field(default_factory=list)
    selected_units: list[dict[str, Any]] = Field(default_factory=list)
    omitted_topics: list[dict[str, Any]] = Field(default_factory=list)
    reference_de: str = ""
    reference_fr: str = ""
    components: dict[str, float] = Field(default_factory=dict)


class SelectedUnit(BaseModel):
    unit_id: str
    source_refs: list[SourceRef] = Field(default_factory=list)
    kind: str = ""
    required: bool = True
    speaker: str = "unknown"
    court_treatment: str = "unspecified"
    related_unit_ids: list[str] = Field(default_factory=list)
    qualifier_refs: list[str] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)
    reason: str = ""


class SelectionManifest(BaseModel):
    schema_version: int = 1
    source_hash: str = ""
    source_language: str = ""
    selected_units: list[SelectedUnit] = Field(default_factory=list)
    omitted_unit_ids: list[str] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    alternative_foci: list[str] = Field(default_factory=list)
    reference_case_ids: list[str] = Field(default_factory=list)
    reasons: list[dict[str, str]] = Field(default_factory=list)
    ui_theme: str = ""
    context_mode: str = "full"


class VerificationFinding(BaseModel):
    target_language: str
    unit_id: str = ""
    error_code: str
    severity: Literal["major", "minor", "info"] = "major"
    source_refs: list[str] = Field(default_factory=list)
    detail: str = ""


class LanguageDraft(BaseModel):
    text: str = ""
    coverage: list[dict[str, str]] = Field(default_factory=list)
    repairs: int = 0
    status: str = "ok"


ERROR_CODES = {
    "MISSING_UNIT",
    "MISSING_QUALIFIER",
    "UNGROUNDED_NUMBER",
    "UNGROUNDED_PROVISION",
    "EMPTY_OUTPUT",
    "INVALID_MODEL_JSON",
    "TRUNCATED_OUTPUT",
    "QUOTE_NOT_IN_SOURCE",
    "ROLE_MISMATCH",
    "OPEN_QUESTION_AS_DECIDED",
    "CROSS_LINGUAL_GAP",
    "CONTEXT_BUDGET",
}
