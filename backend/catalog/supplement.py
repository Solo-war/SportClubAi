"""Strict, versioned metadata that supplements facts absent from the OWL file."""

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Literal
from urllib.parse import urlparse

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from backend.catalog.ontology import OntologySnapshot
from backend.plan_contract import Candidate, CatalogEvaluation, EvaluateCandidatesRequest, Evidence


POLICY_REVISION = "catalog-evaluation-v1"


class SupplementError(RuntimeError):
    """The approved supplemental metadata is missing or invalid."""


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class EquipmentReference(_StrictModel):
    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    source_uri: str = Field(min_length=1)
    source_revision: str = Field(min_length=1)
    reviewed_by: str = Field(min_length=1)
    reviewed_at: AwareDatetime
    record_version: str = Field(min_length=1)

    @field_validator("source_uri")
    @classmethod
    def source_uri_is_http(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source_uri must be an absolute HTTP(S) URL")
        return value


class ScopeEvidence(_StrictModel):
    profile_scope: Literal["declared_limitation_set"]
    covered_limitation_iris: tuple[str, ...] = Field(min_length=1)
    decision_basis: str = Field(min_length=1)
    record_version: str = Field(min_length=1)

    @field_validator("covered_limitation_iris", mode="before")
    @classmethod
    def freeze_covered_limitations(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @field_validator("covered_limitation_iris")
    @classmethod
    def covered_limitations_are_unique(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("covered_limitation_iris must be unique")
        return value


class ExerciseSupplement(_StrictModel):
    exercise_iri: str = Field(min_length=1)
    equipment_ids: tuple[str, ...] | None
    source_uri: str = Field(min_length=1)
    source_revision: str = Field(min_length=1)
    reviewed_by: str = Field(min_length=1)
    reviewed_at: AwareDatetime
    record_version: str = Field(min_length=1)
    evidence: tuple[ScopeEvidence, ...] = Field(default_factory=tuple)

    @field_validator("equipment_ids", mode="before")
    @classmethod
    def freeze_equipment_ids(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @field_validator("evidence", mode="before")
    @classmethod
    def freeze_evidence(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @field_validator("source_uri")
    @classmethod
    def source_uri_is_http(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source_uri must be an absolute HTTP(S) URL")
        return value

    @model_validator(mode="after")
    def equipment_ids_are_unique(self):
        if self.equipment_ids is not None and len(set(self.equipment_ids)) != len(self.equipment_ids):
            raise ValueError("equipment_ids must be unique")
        return self


class EducationalExerciseSupplement(_StrictModel):
    exercise_iri: str = Field(min_length=1)
    record_version: str = Field(min_length=1)
    review_type: Literal["educational_only"]
    note: str = Field(min_length=1)
    equipment_ids: None = None


class _SupplementDocument(_StrictModel):
    schema_version: Literal[1]
    revision: str = Field(min_length=1)
    origin: Literal["approved", "educational_fixture"] = "approved"
    equipment_references: list[EquipmentReference]
    records: list[ExerciseSupplement | EducationalExerciseSupplement]


@dataclass(frozen=True)
class Supplement:
    revision: str
    content_digest: str
    equipment_by_id: Mapping[str, EquipmentReference]
    record_by_exercise_iri: Mapping[str, ExerciseSupplement | EducationalExerciseSupplement]
    educational: bool


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def load_supplement(path: Path, snapshot: OntologySnapshot, *, educational: bool = False) -> Supplement:
    path = Path(path)
    if not path.is_file():
        raise SupplementError(f"Supplement file does not exist: {path}")
    raw = path.read_bytes()
    try:
        document = _SupplementDocument.model_validate(
            json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        )
        if educational != (document.origin == "educational_fixture"):
            raise SupplementError("Supplement origin does not match the catalog profile")
        if educational and document.equipment_references:
            raise SupplementError("Educational supplement cannot assert approved equipment")
        if any(isinstance(item, EducationalExerciseSupplement) != educational for item in document.records):
            raise SupplementError("Supplement record review type does not match catalog profile")
        equipment = {item.id: item for item in document.equipment_references}
        if len(equipment) != len(document.equipment_references):
            raise SupplementError("Duplicate equipment reference id")
        records = {item.exercise_iri: item for item in document.records}
        if len(records) != len(document.records):
            raise SupplementError("Duplicate exercise supplement IRI")
        for iri, record in records.items():
            if iri not in snapshot.exercise_by_iri:
                raise SupplementError(f"Supplement references unknown exercise IRI: {iri}")
            if record.equipment_ids is not None:
                unknown_equipment = set(record.equipment_ids) - set(equipment)
                if unknown_equipment:
                    raise SupplementError(f"Unknown equipment ids for {iri}: {sorted(unknown_equipment)}")
            for evidence in record.evidence if isinstance(record, ExerciseSupplement) else ():
                unknown_limitations = set(evidence.covered_limitation_iris) - set(snapshot.limitation_by_iri)
                if unknown_limitations:
                    raise SupplementError(f"Unknown limitation IRIs in evidence for {iri}: {sorted(unknown_limitations)}")
        return Supplement(
            revision=document.revision,
            content_digest=sha256(raw).hexdigest(),
            equipment_by_id=MappingProxyType(equipment),
            record_by_exercise_iri=MappingProxyType(records),
            educational=educational,
        )
    except SupplementError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError, ValueError, TypeError) as error:
        raise SupplementError(f"Invalid supplement: {error}") from error


def catalog_version(snapshot: OntologySnapshot, supplement: Supplement) -> str:
    payload = ":".join((snapshot.ontology_version, supplement.content_digest, POLICY_REVISION))
    return sha256(payload.encode("utf-8")).hexdigest()


def form_references(snapshot: OntologySnapshot, supplement: Supplement) -> dict:
    version = catalog_version(snapshot, supplement)
    limitations = [
        {"id": iri, "label": label or iri.rsplit("#", 1)[-1]}
        for iri, label in sorted(snapshot.limitation_by_iri.items())
    ]
    equipment = [
        {"id": item.id, "label": item.label}
        for item in sorted(supplement.equipment_by_id.values(), key=lambda row: row.id)
    ]
    return {
        "catalog_version": version,
        "exercise_iris": sorted(snapshot.exercise_by_iri),
        "limitation_iris": [item["id"] for item in limitations],
        "equipment_ids": [item["id"] for item in equipment],
        "limitations": limitations,
        "equipment": equipment,
    }


def evaluate(
    request: EvaluateCandidatesRequest,
    snapshot: OntologySnapshot,
    supplement: Supplement,
    *, allow_self_report: bool = True,
) -> CatalogEvaluation:
    requested = list(dict.fromkeys(request.exercise_iris))
    candidates = []
    unknown_iris = []
    declared_scope = bool(request.limitation_iris)
    known_limitations = set(snapshot.limitation_by_iri)
    invalid_limitations = set(request.limitation_iris) - known_limitations
    if invalid_limitations:
        raise SupplementError(f"Unknown limitation IRIs in evaluation request: {sorted(invalid_limitations)}")

    for iri in requested:
        exercise = snapshot.exercise_by_iri.get(iri)
        if exercise is None:
            unknown_iris.append(iri)
            continue

        item = supplement.record_by_exercise_iri.get(iri)
        matching_evidence = None
        if declared_scope and isinstance(item, ExerciseSupplement):
            wanted = set(request.limitation_iris)
            matching_evidence = next(
                (record for record in item.evidence if wanted <= set(record.covered_limitation_iris)), None
            )
        if not declared_scope and allow_self_report and not supplement.educational:
            # Training calls this only with a ready PlanContext. Such a context
            # has an empty limitation list exactly when the client selected
            # `none_confirmed`; this is scoped self-report, not clinical clearance.
            evidence = Evidence(
                state="confirmed_for_scope", profile_scope="none_confirmed",
                covered_limitation_iris=[], context_version=request.context_version,
            )
        elif matching_evidence:
            evidence = Evidence(
                state="confirmed_for_scope", profile_scope=None,
                covered_limitation_iris=matching_evidence.covered_limitation_iris,
                context_version=request.context_version,
            )
        else:
            evidence = Evidence(state="missing")

        candidates.append(Candidate(
            exercise_iri=iri,
            display_name=iri.rsplit("#", 1)[-1].replace("_", " "),
            exercise_focus=exercise.focus,
            estimated_position_minutes=exercise.duration_minutes,
            required_equipment_ids=item.equipment_ids if item else None,
            known_contraindication_iris=sorted(exercise.contraindicated_for) or None,
            is_catalog_verified=exercise.is_catalog_verified,
            evidence=evidence,
        ))

    return CatalogEvaluation(
        catalog_version=catalog_version(snapshot, supplement),
        source="owl_v2_2",
        dataset_origin="educational_fixture" if supplement.educational else None,
        candidates=candidates,
        unknown_iris=unknown_iris,
    )
