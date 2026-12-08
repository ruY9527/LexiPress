"""Strict EvidenceTutor request/response contracts."""
from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .learning_refs import SourceAnchor

TutorMode = Literal["word", "sentence", "paragraph", "article", "compare"]
ClaimKind = Literal["text_fact", "language_analysis", "inference", "background"]


class TutorHistoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class TutorQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    mode: TutorMode
    article_ids: list[str] = Field(min_length=1, max_length=5)
    article_revisions: dict[str, str]
    question: str = Field(min_length=1, max_length=1200)
    selected_anchors: list[SourceAnchor] = Field(default_factory=list, max_length=10)
    language: Literal["zh-CN"] = "zh-CN"
    history: list[TutorHistoryItem] = Field(default_factory=list, max_length=6)

    @field_validator("question")
    @classmethod
    def strip_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("question cannot be empty")
        return value

    @field_validator("article_ids")
    @classmethod
    def unique_articles(cls, value: list[str]) -> list[str]:
        result = list(dict.fromkeys(value))
        if not result:
            raise ValueError("article_ids cannot be empty")
        return result

    @model_validator(mode="after")
    def validate_coordinates(self):
        if set(self.article_revisions) != set(self.article_ids):
            raise ValueError("article_revisions must match article_ids")
        if any(not value.startswith("ar_") or len(value) != 67 for value in self.article_revisions.values()):
            raise ValueError("invalid article revision")
        if sum(len(item.content) for item in self.history) > 6000:
            raise ValueError("history exceeds 6000 code points")
        if any(anchor.article_id not in self.article_ids for anchor in self.selected_anchors):
            raise ValueError("anchor article is not selected")
        if self.mode in ("word", "sentence", "paragraph") and not self.selected_anchors:
            raise ValueError("selected anchors are required")
        if self.mode == "compare" and len(self.selected_anchors) < 2:
            raise ValueError("compare requires at least two anchors")
        return self


class TutorClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=80)
    kind: ClaimKind
    text: str = Field(min_length=1, max_length=8000)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)


class EvidenceUnit(SourceAnchor):
    id: str = Field(min_length=1, max_length=80)
    verification: Literal["source_matched"] = "source_matched"


class TutorAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer_id: UUID
    status: Literal["answered", "insufficient_evidence"]
    claims: list[TutorClaim]
    evidence: list[EvidenceUnit]
    context_scope: Literal["selection", "selection_with_neighbors", "article", "partial", "compare"]
    limitations: list[str] = Field(default_factory=list)
    model: str
    prompt_version: Literal["tutor-v1"] = "tutor-v1"


class ModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["answered", "insufficient_evidence"]
    claims: list[TutorClaim] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list, max_length=20)


class TutorCapabilities(BaseModel):
    available: bool
    reason: str = ""
    modes: list[str] = Field(default_factory=lambda: ["word", "sentence", "paragraph", "article", "compare"])
    streaming: bool = False
    max_question_chars: int = 1200
    max_articles: int = 5
