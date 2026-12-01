from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional, Sequence


@dataclass(frozen=True)
class MisconceptionEntry:
    id: str
    text: str


@dataclass(frozen=True)
class DiagnosisInput:
    subject: str
    construct: str
    question: str
    correct_answer: str
    student_answer: str
    catalog: Sequence[MisconceptionEntry] = field(repr=False)
    options: Optional[dict[str, str]] = None
    images: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Case:
    key: str
    question_id: str
    option: str
    gold_id: str
    item: DiagnosisInput


@dataclass
class DiagnosisResult:
    ranked_ids: list[str]
    top1_id: Optional[str]
    catalog_match: bool
    confidence: Literal["high", "medium", "low"]
    error_derivation: str
    reproduces_wrong_answer: bool
    error_operation: str
    alternative_hypothesis: str
    first_error_quote: str
    distinguishing_probe: str
    rescue_triggered: bool
    l1_retried: bool
    stage_traces: dict
