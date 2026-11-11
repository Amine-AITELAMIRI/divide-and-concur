from typing import Literal
from .project_types import ProjectType
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator

COLORS = ["#6254CC", "#256B57", "#80591E", "#9262AB", "#B34764", "#6E7C30", "#087F9C", "#7B6558"]

class Record(BaseModel):
    model_config = ConfigDict(extra="forbid",allow_inf_nan=False)

class Member(Record):
    id: str = Field(min_length=1, max_length=60, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=80)
    target: float = Field(ge=0, le=100)
    color: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")

class SourceRange(Record):
    passage_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)

class Character(Record):
    id: str
    text: str
    bbox: list[float]
    quad: list[list[float]]

class Word(Record):
    id: str
    text: str
    start: int
    end: int
    bbox: list[float]

class Passage(Record):
    source_kind: Literal['text', 'ocr', 'visual'] = 'text'
    id: str
    page: int
    block: int
    order: int
    text: str
    analysis_text: str
    bbox: list[float]
    display_bbox: list[float]
    chars: list[Character]
    words: list[Word]
    unreliable: bool = False

class PageInfo(Record):
    number: int
    width: float
    height: float
    rotation: int
    cropbox: list[float]
    warnings: list[str]

class Source(Record):
    upload_kind: Literal['pdf', 'image'] = 'pdf'
    sha256: str
    pages: list[PageInfo]
    passages: list[Passage]
    warnings: list[str]

class Deliverable(Record):
    text: str = Field(min_length=1, max_length=1500)
    refs: list[SourceRange] = []

class Estimate(Record):
    low: float = Field(ge=0, le=1000)
    likely: float = Field(ge=0, le=1000)
    high: float = Field(ge=0, le=1000)
    rationale: str = Field(min_length=1, max_length=1500)

    @model_validator(mode="after")
    def ordered(self):
        if not self.low <= self.likely <= self.high:
            raise ValueError("Effort requires low <= likely <= high.")
        return self

class Scores(Record):
    implementation: Estimate
    experiment_preparation: Estimate
    analysis_writing: Estimate
    verification: Estimate
    integration: Estimate

    def total(self, level="likely"):
        return round(sum(getattr(getattr(self, name), level) for name in type(self).model_fields), 4)

class ComputeFactor(Record):
    label: str = Field(min_length=1, max_length=120)
    value: int | None = Field(default=None, ge=1)

class ComputeDemand(Record):
    factors: list[ComputeFactor] = []
    unit: str = Field(default="", max_length=120)
    dimensions: str = Field(default="", max_length=600)
    sequential: str = Field(default="", max_length=600)
    reuse: str = Field(default="", max_length=600)
    assumptions: str = Field(default="", max_length=1000)

    def count(self):
        import math
        return math.prod(f.value for f in self.factors) if self.factors and all(f.value is not None for f in self.factors) else None

class PlannedTask(Record):
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=160)
    origin: Literal["stated", "inferred"]
    necessity: str = Field(max_length=1500)
    refs: list[SourceRange] = Field(min_length=1)
    criteria: list[Deliverable] = Field(min_length=1)
    scores: Scores
    compute: ComputeDemand
    compute_count_confirmed: bool = False

class SourceClassification(Record):
    id: str
    category: Literal["required", "optional", "shared", "context"]
    refs: list[SourceRange] = Field(min_length=1)
    task_ids: list[str] = []
    summary: str = Field(max_length=1500)

class SourceInterpretation(Record):
    finding_id: str
    source_sha256: str
    plan_fingerprint: str
    outcome: Literal['covered', 'not_requirement', 'uncertain', 'missing']
    reason: str = Field(min_length=1, max_length=1000)
    evidence: list[SourceRange] = Field(min_length=1)
    requirement_refs: list[SourceRange] = []


class PlanningIssue(Record):
    allocation_impact: Literal['advisory','blocking'] | None = None
    impact_reason: str = ''
    id: str
    kind: Literal["extraction", "scope", "coverage", "estimate", "dependency", "assumption"]
    severity: Literal["info", "review", "blocking"]
    message: str = Field(min_length=1, max_length=2500)
    task_ids: list[str] = []
    refs: list[SourceRange] = []
    resolution: str = Field(default="", max_length=2500)

def issue_blocks(issue):
    if issue.resolution.strip():
        return False
    if issue.allocation_impact == 'blocking' or issue.severity == 'blocking':
        return True
    return issue.severity != 'info' and not (issue.allocation_impact == 'advisory' and issue.impact_reason.strip())

class VisualFindingAssessment(Record):
    finding_id: str
    outcome: Literal['clear','advisory','blocking']
    observation: str = Field(min_length=1,max_length=2500)

class RecordedVisualAssessment(VisualFindingAssessment):
    page: int = Field(ge=1)
    source_sha256: str

class Requirement(Record):
    tasks: list[PlannedTask] = []
    scope: Literal["required", "optional"] = "required"
    selected: bool = True
    alternative_group: str | None = None
    owner_locked: bool = False
    estimate_stale: bool = False

    title: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=2500)
    deliverables: list[Deliverable] = []
    id: str = Field(min_length=1, max_length=100)
    refs: list[SourceRange] = Field(min_length=1)
    context_refs: list[SourceRange] = []
    category: Literal["assignable", "shared", "context"]
    owner: str | None = None
    effort: float = Field(default=1, ge=0, le=1000)
    rationale: str = Field(default="", max_length=2000)
    inseparable: bool = False
    needs_review: bool = False

    @model_validator(mode="after")
    def workload_rules(self):
        if self.category == "assignable" and self.effort <= 0:
            raise ValueError("Assignable requirements need positive relative effort.")
        return self

class Dependency(Record):
    blocking: bool = True
    source: str
    target: str
    kind: Literal["stated", "inferred"]
    explanation: str = Field(max_length=1500)
    refs: list[SourceRange] = []
    artifact: str = Field(default="", max_length=1000)

class Revision(Record):
    project_type: ProjectType | None = None
    project_description: str = Field(default="", max_length=1000)

    @field_validator("project_description")
    @classmethod
    def trim_project_description(cls, value):
        return value.strip()

    project_deadline: str | None = None

    @field_validator('project_deadline')
    @classmethod
    def valid_deadline(cls, value):
        if value is not None:
            import re
            from datetime import date
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                raise ValueError('Use a project deadline in YYYY-MM-DD format.')
            date.fromisoformat(value)
        return value

    source_interpretations: list[SourceInterpretation] = []
    visual_assessments: list[RecordedVisualAssessment] = []
    format_version: Literal[1, 2, 3] = 1
    classifications: list[SourceClassification] = []
    planning_issues: list[PlanningIssue] = []
    rubric_version: str = ""
    prompt_version: str = ""
    planning_check_stale: bool = False
    allocation: dict = {}
    assumptions: list[str] = []
    members: list[Member] = Field(min_length=1, max_length=8)
    requirements: list[Requirement]
    dependencies: list[Dependency] = []
    notes: list[str] = []
    extraction_acknowledged: bool = False
    review_decisions: dict[str, str] = {}

    @model_validator(mode="after")
    def member_rules(self):
        if abs(sum(m.target for m in self.members) - 100) > .01:
            raise ValueError("Target effort shares must total 100%.")
        if len({m.id for m in self.members}) != len(self.members):
            raise ValueError("Member IDs must be unique.")
        if len({m.name.strip().casefold() for m in self.members}) != len(self.members) or any(not m.name.strip() for m in self.members):
            raise ValueError("Member names must be nonempty and unique.")
        return self

class Edit(Record):
    expected_revision: int = Field(ge=1)
    revision: Revision

class Version(Record):
    expected_revision: int = Field(ge=1)

class Approval(Version):
    acknowledge_imbalance: bool = False

class AnalysisRequest(Version):
    operation: Literal["generate", "repair", "audit", "resume"] = "generate"
    checkpoint_id: str | None = None
    provider: Literal["openai", "gemini"] | None = None

class Rebalance(Version):
    apply: bool = False

class Split(Version):
    requirement_id: str
    ref_index: int = Field(ge=0)
    offset: int = Field(ge=0)
    confirm_independent: bool

class Merge(Version):
    requirement_ids: list[str] = Field(min_length=2)

class Workload(Record):
    member_id: str
    target: float
    estimated: float
    count: int
    low: float = 0
    high: float = 0
    points: float = 0
    optional_points: float = 0

class Metrics(Record):
    workloads: list[Workload]
    handoffs: list[Dependency]
    unassigned: list[str]
    unresolved: list[str]
    compromises: list[str]

class AnalysisJob(Record):
    id: str
    project: str
    base: int
    status: Literal['running','completed','failed','stale','interrupted','cancelled']
    stage: str
    error: str | None
    created: str
    updated: str
    details: str

class RevisionInfo(Record):
    number: int
    created: str

class ProjectSummary(Record):
    id: str
    name: str
    created: str
    current: int
    approved: int | None

class ProjectRecord(Record):
    expires_at: str | None = None
    management_url: str | None = None
    id: str
    name: str
    created: str
    current_revision: int
    approved_revision: int | None
    source: Source
    revision: Revision
    jobs: list[AnalysisJob]
    history: list[RevisionInfo]
    metrics: Metrics
    validation: list[str]
    source_checks: list[PlanningIssue] = []
    layout: dict = {}

class ExportRecord(Record):
    id: str
    revision: int
    url: str
