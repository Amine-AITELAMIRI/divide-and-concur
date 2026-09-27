from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

COLORS = ["#6254CC", "#256B57", "#80591E", "#9262AB", "#B34764", "#6E7C30", "#087F9C", "#7B6558"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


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
    id: str
    page: int
    block: int
    order: int
    text: str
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
    sha256: str
    pages: list[PageInfo]
    passages: list[Passage]
    warnings: list[str]


class Deliverable(Record):
    text: str = Field(min_length=1, max_length=1500)
    refs: list[SourceRange] = []


class Requirement(Record):
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=2500)
    deliverables: list[Deliverable] = []
    refs: list[SourceRange] = Field(min_length=1)
    context_refs: list[SourceRange] = []
    category: Literal["assignable", "shared", "context"]
    owner: str | None = None
    effort: float = Field(default=1, ge=0, le=1000)
    inseparable: bool = False
    needs_review: bool = False


class Dependency(Record):
    source: str
    target: str
    kind: Literal["stated", "inferred"]
    explanation: str = Field(default="", max_length=1500)
    refs: list[SourceRange] = []


class Revision(Record):
    members: list[Member] = []
    requirements: list[Requirement] = []
    dependencies: list[Dependency] = []
    project_deadline: str | None = None
    notes: list[str] = []
    extraction_acknowledged: bool = False

    @model_validator(mode="after")
    def member_rules(self):
        if abs(sum(m.target for m in self.members) - 100) > .01:
            raise ValueError("Target effort shares must total 100%.")
        if len({m.id for m in self.members}) != len(self.members):
            raise ValueError("Member IDs must be unique.")
        return self


class ProjectSummary(Record):
    id: str
    name: str
    created: str
    current: int
    approved: int | None = None


class Workload(Record):
    member_id: str
    target: float
    estimated: float
    count: int


class Metrics(Record):
    workloads: list[Workload]
    handoffs: list[Dependency]
    unassigned: list[str]
    unresolved: list[str]
    compromises: list[str]


class ProjectRecord(Record):
    id: str
    name: str
    created: str
    current_revision: int
    approved_revision: int | None = None
    source: Source
    revision: Revision
    jobs: list[dict] = []
    history: list[dict] = []
    metrics: Metrics
    validation: list[str]


class Edit(Record):
    expected_revision: int
    revision: Revision


class Approval(Record):
    expected_revision: int
    acknowledge_imbalance: bool = False


class Version(Record):
    expected_revision: int


class Split(Record):
    expected_revision: int
    requirement_id: str
    ref_index: int = 0
    offset: int
    confirm_independent: bool = False


class Merge(Record):
    expected_revision: int
    requirement_ids: list[str]


class ExportRecord(Record):
    id: str
    revision: int
    url: str
