"""Domain models, constants, and API schemas for CS Learning Mentor OS."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# 14-Principle Framework Constants
# ---------------------------------------------------------------------------

CS_DOMAINS: list[str] = [
    "Computer Science Fundamentals",
    "Algorithms and Data Structures",
    "Mathematics for Computer Science",
    "Computer Architecture",
    "Operating Systems",
    "Programming Languages",
    "Software Engineering",
    "Systems Programming",
    "Networking",
    "Databases",
    "Distributed Systems",
    "Digital Hardware",
    "Embedded Systems",
    "Storage Systems",
    "Cybersecurity",
    "Artificial Intelligence",
    "Machine Learning",
    "Data Science",
]

TOPIC_CHARACTERISTICS: list[str] = [
    "Conceptual",
    "Mathematical",
    "Algorithmic",
    "Architectural",
    "Mechanistic",
    "Programming",
    "Systems-oriented",
    "Experimental",
    "Design-oriented",
]

TEACHING_STRATEGIES: list[str] = [
    "Mental Models",
    "Worked Examples",
    "Retrieval Practice",
    "Feynman Technique",
    "Socratic Dialogue",
    "Step-by-step Derivation",
    "Tracing and Simulation",
    "Diagrams and Data Flows",
    "Source-code Exploration",
    "Experiments",
    "Trade-off Analysis",
    "Debugging Scenarios",
]

DifficultyLevel = Literal["beginner", "intermediate", "advanced", "expert"]
CognitiveStage = Literal["unread", "read", "understood", "explained", "applied", "mastered"]
SourceStatus = Literal["verified_pack", "user_outline", "ai_draft_unverified"]
DimensionKey = Literal[
    "conceptual",
    "mechanism",
    "analytical",
    "practical",
    "problem_solving",
    "retention",
]

ASSESSABLE_DIMENSIONS: tuple[DimensionKey, ...] = (
    "conceptual",
    "mechanism",
    "analytical",
    "practical",
    "problem_solving",
)

ALL_DIMENSIONS: tuple[DimensionKey, ...] = (
    "conceptual",
    "mechanism",
    "analytical",
    "practical",
    "problem_solving",
    "retention",
)

DIMENSION_LABELS: dict[str, dict[str, str]] = {
    "conceptual": {"en": "Conceptual Understanding", "zh": "概念理解"},
    "mechanism": {"en": "Mechanism Understanding", "zh": "底層機制"},
    "analytical": {"en": "Analytical Reasoning", "zh": "分析推導"},
    "practical": {"en": "Practical Application", "zh": "實務應用"},
    "problem_solving": {"en": "Problem Solving", "zh": "問題解決"},
    "retention": {"en": "Long-term Retention", "zh": "長期記憶"},
}

STAGE_ORDER: dict[str, int] = {
    "unread": 0,
    "read": 1,
    "understood": 2,
    "explained": 3,
    "applied": 4,
    "mastered": 5,
}

MentorCommand = Literal[
    "free",
    "start_learning",
    "diagnose_prereqs",
    "explain",
    "feynman_check",
    "quiz",
    "challenge",
    "review",
    "roadmap",
    "deep_dive",
    "generate_widget",
    "capstone_viva",
]


# ---------------------------------------------------------------------------
# Background Assessor Strict Schema (Red Fix #2)
# ---------------------------------------------------------------------------

class DimensionAssessment(BaseModel):
    dimension: Literal["conceptual", "mechanism", "analytical", "practical", "problem_solving"]
    score: int = Field(ge=0, le=4)
    evidence_quote: str = Field(min_length=2, max_length=400)
    reasoning: str = Field(min_length=2, max_length=400)


class MisconceptionFinding(BaseModel):
    description: str = Field(min_length=3, max_length=400)
    evidence_quote: str = Field(min_length=2, max_length=400)


class SuggestedSubunit(BaseModel):
    title: str = Field(min_length=2, max_length=120)
    summary: str = Field(default="", max_length=300)
    reason: str = Field(min_length=2, max_length=300)
    evidence_quote: str = Field(min_length=2, max_length=400)


class AssessorOutput(BaseModel):
    """Strict schema validated on independent Assessor LLM output.

    NOTE: `retention` is deliberately excluded — Long-term Retention (0-4) is
    computed deterministically by `srs.py` from spaced review logs.
    """

    should_update: bool = True
    summary: str = Field(default="", max_length=500)
    dimension_updates: list[DimensionAssessment] = Field(default_factory=list)
    new_misconceptions: list[MisconceptionFinding] = Field(default_factory=list)
    resolved_misconception_ids: list[str] = Field(default_factory=list)
    new_unresolved_questions: list[str] = Field(default_factory=list)
    suggested_subunits: list[SuggestedSubunit] = Field(default_factory=list)
    recommended_stage: CognitiveStage | None = None
    recommended_difficulty: DifficultyLevel | None = None
    review_recall_score: int | None = Field(default=None, ge=0, le=4)
    prerequisite_updates: list[dict[str, str]] = Field(default_factory=list)

    @field_validator("new_unresolved_questions")
    @classmethod
    def _clean_questions(cls, v: list[str]) -> list[str]:
        return [q.strip()[:300] for q in v if q and q.strip()][:5]


# ---------------------------------------------------------------------------
# API Request Models
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=6)
    new_username: str | None = None


class SettingsUpdateRequest(BaseModel):
    teacher_model: str | None = None
    assessor_model: str | None = None
    voice_mode: Literal["whisper", "webspeech", "auto"] | None = None


class TopicCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    domain: str = "Computer Science Fundamentals"
    characteristics: list[str] = Field(default_factory=lambda: ["Conceptual", "Mechanistic"])
    description: str = ""
    difficulty: DifficultyLevel = "beginner"
    outline_markdown: str = ""
    use_ai_roadmap: bool = True

    @field_validator("title")
    @classmethod
    def _clean_topic_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("請輸入主題名稱")
        return cleaned


class FeynmanNoteItem(BaseModel):
    id: str = ""
    title: str = Field(default="", max_length=300)
    content: str = Field(default="", max_length=20000)
    created_at: str = ""
    updated_at: str = ""


class FeynmanNoteCreateRequest(BaseModel):
    title: str = Field(default="", max_length=300)
    content: str = Field(default="", max_length=20000)

    @field_validator("content")
    @classmethod
    def _validate_note_not_both_empty(cls, v: str, info: Any) -> str:
        title_val = str((info.data or {}).get("title") or "").strip()
        if not title_val and not v.strip():
            raise ValueError("請輸入筆記標題或內容")
        return v


class FeynmanNoteUpdateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    content: str | None = Field(default=None, max_length=20000)


class UnitBlueprintOutput(BaseModel):
    """Strict 4-part Unit Blueprint generated by the Automatic Unit Architect."""

    summary: str = Field(min_length=6, max_length=600)
    scope_exclusions: list[str] = Field(default_factory=list)
    core_mechanisms: list[str] = Field(default_factory=list)
    context_links: list[str] = Field(default_factory=list)
    common_misconceptions: list[str] = Field(default_factory=list)
    analogy: str = Field(default="", max_length=400)
    learning_objectives: list[str] = Field(default_factory=list)

    @field_validator("summary")
    @classmethod
    def _clean_summary(cls, v: str) -> str:
        return " ".join(v.strip().split())[:600]

    @field_validator(
        "scope_exclusions",
        "core_mechanisms",
        "context_links",
        "common_misconceptions",
        "learning_objectives",
    )
    @classmethod
    def _clean_str_list(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in v or []:
            s = " ".join(str(item or "").strip().split())[:300]
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out[:6]


class GenerateBlueprintRequest(BaseModel):
    also_research: bool = False


class ConceptUpdateRequest(BaseModel):
    title: str | None = None
    summary: str | None = None
    analogy: str | None = None
    stage: CognitiveStage | None = None
    difficulty: DifficultyLevel | None = None
    feynman_note: str | None = None
    feynman_notes: list[FeynmanNoteItem] | None = None
    core_mechanisms: list[str] | None = None
    scope_exclusions: list[str] | None = None
    context_links: list[str] | None = None
    practical_applications: list[str] | None = None
    common_misconceptions: list[str] | None = None
    learning_objectives: list[str] | None = None
    reference_hint: str | None = None
    blueprint_status: Literal["", "draft", "auto", "edited"] | None = None
    explain_article: str | None = None
    source_status: SourceStatus | None = None


class ExplainArticleUpdateRequest(BaseModel):
    content: str = Field(default="", max_length=200_000)


class ObsidianSyncRequest(BaseModel):
    direction: Literal["both", "pull", "push"] = "both"


class ConceptCreateRequest(BaseModel):
    chapter_num: int = Field(default=1, ge=1, le=99)
    chapter_title: str = Field(default="", max_length=300)
    title: str = Field(min_length=1, max_length=1000)
    summary: str = ""
    core_mechanisms: list[str] = Field(default_factory=list)
    scope_exclusions: list[str] = Field(default_factory=list)
    context_links: list[str] = Field(default_factory=list)
    common_misconceptions: list[str] = Field(default_factory=list)
    learning_objectives: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)
    parent_concept_id: str | None = None

    @field_validator("title")
    @classmethod
    def _clean_concept_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("請輸入單元名稱")
        return cleaned


class SpawnSubunitRequest(BaseModel):
    title: str = Field(min_length=1, max_length=2000)
    summary: str = Field(default="", max_length=4000)
    reason: str = Field(default="", max_length=4000)

    @field_validator("title")
    @classmethod
    def _clean_subunit_title(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("請輸入想拆出來弄懂的觀念")
        return cleaned


class MoveConceptRequest(BaseModel):
    parent_concept_id: str | None = None
    position: Literal["inside", "before", "after"] = "inside"
    anchor_concept_id: str | None = None


class SubunitReorgItem(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    parent_id: str | None = None
    order: int = 0


class SubunitReorgOutput(BaseModel):
    summary: str = Field(default="", max_length=600)
    items: list[SubunitReorgItem] = Field(default_factory=list)


class LayoutSnapshotItem(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    parent_concept_id: str | None = None
    order_idx: int = 0
    depth: int = 0
    chapter_num: int = 1
    chapter_title: str = ""
    depends_on: list[str] = Field(default_factory=list)


class RestoreLayoutRequest(BaseModel):
    snapshot: list[LayoutSnapshotItem] = Field(min_length=1)


class PrerequisiteUpdateRequest(BaseModel):
    status: Literal["unknown", "known", "gap", "remediated"]
    diagnostic_note: str | None = None


class ManualDimensionOverrideRequest(BaseModel):
    concept_id: str | None = None
    dimension: DimensionKey
    score: int = Field(ge=0, le=4)
    note: str = "學習者手動校正"


class MisconceptionCreateRequest(BaseModel):
    concept_id: str | None = None
    description: str = Field(min_length=1, max_length=2000)
    evidence_quote: str = Field(default="手動記錄", max_length=2000)


class MisconceptionUpdateRequest(BaseModel):
    status: Literal["active", "resolved"]
    resolution_note: str = ""


class UnresolvedQuestionRequest(BaseModel):
    concept_id: str | None = None
    question: str = Field(min_length=1, max_length=2000)


class UnresolvedQuestionUpdateRequest(BaseModel):
    status: Literal["open", "answered"]
    answer_note: str = ""


class ReviewRecordRequest(BaseModel):
    recall_score: int = Field(ge=0, le=4)
    note: str = ""


class ChatTurnRequest(BaseModel):
    topic_id: str
    concept_id: str | None = None
    command: MentorCommand = "free"
    message: str = Field(default="", max_length=12000)
    closed_book: bool = False
    capstone_index: int | None = None


class WidgetPinRequest(BaseModel):
    topic_id: str
    concept_id: str | None = None
    title: str = Field(min_length=1, max_length=160)
    description: str = ""
    html_content: str = Field(min_length=20, max_length=250_000)
    source: Literal["verified_pack", "ai_generated"] = "ai_generated"


class WidgetTogglePinRequest(BaseModel):
    pinned: bool


class GenericStatusResponse(BaseModel):
    ok: bool = True
    detail: str = ""
    data: dict[str, Any] = Field(default_factory=dict)
