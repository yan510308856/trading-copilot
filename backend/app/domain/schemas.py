from typing import Literal

from pydantic import ConfigDict, Field

from app.domain.risk import Pattern, StrictModel


class Output(StrictModel):
    model_config = ConfigDict(strict=True, extra="forbid")


Structure = Literal["candidate", "formed", "invalidated", "unclear"]


class Reference(Output):
    ref_id: str
    item_kind: Literal["bar", "event", "rule", "kb_chunk"]
    record_id: str


class Reason(Output):
    text: str
    evidence_refs: list[str]


class Trend(Output):
    regime: Literal["downtrend", "uptrend", "range", "unclear"]
    summary: str
    evidence_refs: list[str]


class Component(Output):
    label: Literal[
        "first_low",
        "second_low",
        "neckline_high",
        "push_1",
        "push_2",
        "push_3",
        "bounce_1",
        "bounce_2",
        "support_level",
        "support_touch",
        "breakout_or_reversal_bar",
    ]
    bar_ref: str
    price: str = Field(pattern=r"^[0-9]+(?:\.[0-9]+)?$")


class PatternResult(Output):
    name: Pattern
    structure_status: Structure
    components: list[Component]
    key_level_behavior: str
    supporting_reasons: list[Reason]
    counter_reasons: list[Reason]
    rule_version_ids: list[str]
    data_gaps: list[str]


class Stage1Output(Output):
    schema_version: Literal["1.0"]
    trend_context: Trend
    pattern: PatternResult
    references: list[Reference]


class Verdict(Output):
    final_pattern_name: Pattern
    final_structure_status: Structure
    unchanged_from_stage1: bool
    objective_delta_reason: str | None
    new_evidence_or_rule_refs: list[str]


class Condition(Output):
    condition_id: str
    description: str
    status: Literal[
        "met",
        "pending_close",
        "pending_final_data",
        "not_met",
        "invalidated",
        "ambiguous",
        "insufficient_data",
    ]
    program_fact_check: str
    explanation: str
    evidence_refs: list[str]
    rule_version_ids: list[str]


class Advice(Reason):
    is_plan_requirement: Literal[False]


class Stage2AOutput(Output):
    schema_version: Literal["1.0"]
    pattern_verdict: Verdict
    conditions: list[Condition]
    advice: list[Advice]
    clarification_question: str | None
    references: list[Reference]


class Source(Output):
    logical_review_id: str
    review_version_id: str
    symbol: str
    trade_date: str


class Reminder(Output):
    profile_version_id: str
    deviation_type: str
    occurrence_count: int
    window_start: str
    window_end: str
    template_text: str
    source_review_refs: list[Source]


class SimilarCase(Output):
    review_version_id: str
    symbol: str
    pattern_type: Pattern
    similarity_score: float
    match_reasons: list[str]


class Stage2BOutput(Output):
    schema_version: Literal["1.0"]
    retrieval_status: Literal["ok", "empty", "error"]
    error_message: str | None
    reminders: list[Reminder]
    similar_cases: list[SimilarCase]


class CombinedOutput(Stage2AOutput):
    discipline: Stage2BOutput


SCHEMAS = {
    "stage1": Stage1Output,
    "stage2a": Stage2AOutput,
    "stage2a_clarified": Stage2AOutput,
    "stage2b": Stage2BOutput,
    "stage2_combined": CombinedOutput,
}
