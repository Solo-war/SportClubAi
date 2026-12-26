from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Level = Literal["beginner", "intermediate", "experienced"]
ResultStatus = Literal["options_ready", "no_options", "review_required"]
PlanMode = Literal["new_plan", "replace_item", "adjust_load", "soft_return"]
SYNTHETIC_CATALOG_SOURCE = "synthetic"
ReviewOutcome = Literal["candidate_evidence_confirmed", "changes_required"]
Positive = Annotated[int, Field(gt=0)]
NonNegative = Annotated[int, Field(ge=0)]
Day = Annotated[int, Field(ge=1, le=7)]


class PlanAnswers(BaseModel):
    goal_code: str
    sessions_per_week: Positive
    available_weekdays: list[Day]
    max_session_minutes: Positive
    preferred_session_minutes: Positive | None = None
    available_equipment_ids: list[str]
    limitations_status: Literal["none_confirmed", "declared"]
    limitation_iris: list[str]


class TrainingProfile(BaseModel):
    training_level: Level


class PlanContext(BaseModel):
    client_id: UUID
    readiness: Literal["ready", "incomplete"]
    context_version: UUID | None
    revision_id: UUID | None
    answers: PlanAnswers | None
    profile_version: UUID | None
    profile: TrainingProfile | None

    @model_validator(mode="after")
    def check_ready(self):
        if self.readiness == "ready" and not all(
            (self.context_version, self.revision_id, self.answers, self.profile_version, self.profile)
        ):
            raise ValueError("Ready context requires a complete versioned snapshot")
        return self


class TimedPrescription(BaseModel):
    kind: Literal["timed"]
    sets: Positive
    duration_seconds: Positive
    rest_seconds: NonNegative | None = None


class RepeatedPrescription(BaseModel):
    kind: Literal["reps"]
    sets: Positive
    reps: Positive
    rest_seconds: NonNegative | None = None


Prescription = Annotated[TimedPrescription | RepeatedPrescription, Field(discriminator="kind")]


class Slot(BaseModel):
    slot_focus: str
    exercise_pool_iris: list[str]
    prescription: Prescription
    replacement_pool_iris: list[str] = Field(default_factory=list)


class SessionTemplate(BaseModel):
    overhead_minutes: NonNegative
    slots: list[Slot]


class PlanTemplate(BaseModel):
    template_key: str
    goal_code: str
    template_level: Level
    sessions_per_week: Positive
    session_template: SessionTemplate


class TemplateCatalog(BaseModel):
    template_version: str
    entries: list[PlanTemplate]


class EvaluateCandidatesRequest(BaseModel):
    exercise_iris: list[str]
    limitation_iris: list[str]
    context_version: UUID


class Evidence(BaseModel):
    state: Literal["missing", "confirmed_for_scope"]
    profile_scope: Literal["none_confirmed"] | None = None
    covered_limitation_iris: list[str] | None = None
    context_version: UUID | None = None


class Candidate(BaseModel):
    exercise_iri: str
    display_name: str | None = None
    exercise_focus: str | None = None
    estimated_position_minutes: Positive | None = None
    required_equipment_ids: list[str] | None = None
    known_contraindication_iris: list[str] | None = None
    is_catalog_verified: bool | None = None
    evidence: Evidence | None = None


class CatalogEvaluation(BaseModel):
    catalog_version: str
    source: str
    dataset_origin: Literal["educational_fixture"] | None = Field(default=None, exclude_if=lambda value: value is None)
    candidates: list[Candidate]
    unknown_iris: list[str]


class PlanPosition(BaseModel):
    exercise_iri: str
    display_name: str | None = None
    slot_focus: str
    estimated_position_minutes: Positive
    prescription: Prescription


class PlanSession(BaseModel):
    weekday: Day
    estimated_total_minutes: Positive
    overhead_minutes: NonNegative
    positions: list[PlanPosition] = Field(min_length=1)


class DecisionSummary(BaseModel):
    """Multi-criteria AHP and Pareto explanation attached to a plan option.

    `criteria` stores normalized cost values in [0, 1] (lower is better).
    `weights` stores normalized AHP weights summing to 1.0 over active criteria.
    `contributions` stores each criterion's utility contribution `weight * (1 - cost)`,
    summing to `score = 1 - sum(weight * cost)`.
    `pareto` is True iff no other eligible option dominates this option across active criteria.
    `pareto_excluded_count` is the count of Pareto-dominated options omitted outside the
    returned top-3 list (always 0 for replacement options, where Pareto never excludes alternatives).
    """

    policy_version: str
    criteria: dict[str, float]
    weights: dict[str, float]
    contributions: dict[str, float]
    score: float
    pareto: bool
    alternate_score: float
    leader_changes: bool
    pareto_excluded_count: int = 0


class Explanation(BaseModel):
    preferred_session_minutes: Positive | None
    total_preference_distance: NonNegative | None
    template_level_distance: NonNegative
    ranking_source: Literal["ml", "fallback", "dss"] | None = Field(default=None, exclude_if=lambda source: source is None)
    ml_model_version: str | None = Field(default=None, exclude_if=lambda value: value is None)
    ml_data_source: str | None = Field(default=None, exclude_if=lambda value: value is None)
    ml_data_as_of: AwareDatetime | None = Field(default=None, exclude_if=lambda value: value is None)
    decision: DecisionSummary | None = Field(default=None, exclude_if=lambda value: value is None)


class PlanOption(BaseModel):
    template_key: str
    template_level: Level
    sessions: list[PlanSession] = Field(min_length=1)
    explanation: Explanation
    replacement_candidate_minutes: Positive | None = Field(default=None, exclude=True)


class SavedOption(PlanOption):
    option_id: UUID


class Diagnostic(BaseModel):
    exercise_iri: str | None
    status: Literal["excluded", "needs_review"]
    code: str
    limitation_iri: str | None = None


class Calculation(BaseModel):
    status: ResultStatus
    options: list[PlanOption]
    diagnostics: list[Diagnostic]
    reason_code: str | None


class InputVersions(BaseModel):
    context_version: UUID
    profile_version: UUID
    catalog_version: str
    template_version: str
    evaluation_policy_version: str
    dataset_origin: Literal["educational_fixture"] | None = Field(default=None, exclude_if=lambda value: value is None)


class PublicReview(BaseModel):
    review_request_id: UUID
    status: Literal["open", "resolved"]
    reason_code: str
    outcome: ReviewOutcome | None = Field(default=None, exclude_if=lambda outcome: outcome is None)


VersionStatus = Literal["active", "paused", "superseded"]


class PublicationResult(BaseModel):
    status: Literal["published"] = "published"
    plan_id: UUID
    plan_version_id: UUID
    version_status: VersionStatus


class RequestConfirmation(PublicationResult):
    option_id: UUID


class ConfirmRequest(BaseModel):
    model_config = {"extra": "forbid"}
    option_id: UUID
    base_plan_version_id: UUID | None = None


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str
    base_plan_version_id: UUID | None = None
    item_id: UUID | None = None
    workout_id: UUID | None = None
    break_days: int | None = Field(default=None, ge=1, le=365)
    rpe: int | None = Field(default=None, ge=1, le=10)


class RevalidateRequest(BaseModel):
    model_config = {"extra": "forbid"}
    plan_version_id: UUID


class PlanValidation(BaseModel):
    result: Literal["passed", "conflict", "not_eligible"]
    reason_codes: list[str]
    estimated_session_minutes: list[Positive | None]


class ValidationInputs(BaseModel):
    context: PlanContext
    catalog: CatalogEvaluation
    versions: InputVersions


class CurrentPosition(PlanPosition):
    item_id: UUID


class CurrentSession(PlanSession):
    session_id: UUID
    positions: list[CurrentPosition]
    checked_estimated_total_minutes: Positive | None = None


class CurrentPlan(BaseModel):
    plan_id: UUID
    plan_version_id: UUID
    version_no: Positive
    version_status: VersionStatus
    execution_allowed: bool
    blocked_reason: str | None
    reason_codes: list[str]
    sessions: list[CurrentSession]
    explanation: Explanation | None = Field(default=None, exclude_if=lambda value: value is None)


class CurrentPlanResult(BaseModel):
    current: CurrentPlan | None


class LoadChange(BaseModel):
    item_id: UUID
    exercise_iri: str
    display_name: str | None
    before: Prescription
    after: Prescription


class LoadAdjustmentDetails(BaseModel):
    policy_version: str
    workout_id: UUID
    base_version_no: Positive
    started_at: datetime
    rpe: int | None
    high_fatigue: bool | None
    reason_codes: list[str]
    changes: list[LoadChange]


class SoftReturnDetails(BaseModel):
    model_version: str
    base_version_no: Positive
    break_days: int | None = None
    break_days_source: Literal["explicit", "confirmed_visits"] | None = None
    rpe: int | None = None
    rpe_source: Literal["explicit", "latest_workout", "default_neutral"] | None = None
    k_load: float | None = None
    activated_rules: list[dict] = Field(default_factory=list)
    reason_codes: list[str]
    changes: list[LoadChange]


class RevalidationResult(PublicationResult):
    status: Literal["checked"] = "checked"
    result: Literal["passed", "conflict", "not_eligible"]
    execution_allowed: bool
    blocked_reason: str | None
    reason_codes: list[str]


class PlanRequestResult(BaseModel):
    request_id: UUID
    mode: PlanMode
    base_plan_version_id: UUID | None = None
    item_id: UUID | None = None
    status: ResultStatus | Literal["needs_info"]
    options: list[SavedOption] = Field(max_length=3)
    diagnostics: list[Diagnostic]
    review: PublicReview | None
    input_versions: InputVersions
    confirmation: RequestConfirmation | None = None
    load_adjustment: LoadAdjustmentDetails | None = Field(default=None, exclude_if=lambda details: details is None)
    soft_return: SoftReturnDetails | None = Field(default=None, exclude_if=lambda details: details is None)

    @model_validator(mode="after")
    def check_outcome(self):
        if self.mode == "adjust_load":
            if (
                self.load_adjustment is None
                or self.soft_return is not None
                or self.review is not None
                or self.status == "review_required"
            ):
                raise ValueError("Load adjustment requires its own explanation")
            ready = self.status == "options_ready"
            if ready != bool(self.load_adjustment.changes) or len(self.options) != int(ready):
                raise ValueError("Load adjustment requires a single changed option when ready")
            return self
        if self.mode == "soft_return":
            if (
                self.soft_return is None
                or self.load_adjustment is not None
                or self.review is not None
                or self.status == "review_required"
            ):
                raise ValueError("Soft return requires its own explanation")
            ready = self.status == "options_ready"
            if ready != bool(self.soft_return.changes) or len(self.options) != int(ready):
                raise ValueError("Soft return requires a single changed option when ready")
            return self
        if self.load_adjustment is not None or self.soft_return is not None or self.status == "needs_info":
            raise ValueError("Adjustment outcome requires adjust_load or soft_return mode")
        if self.status == "options_ready":
            if not self.options or self.review is not None:
                raise ValueError("Ready result requires options and no review")
        elif self.options or self.review is None:
            raise ValueError("Empty result requires a review")
        return self
