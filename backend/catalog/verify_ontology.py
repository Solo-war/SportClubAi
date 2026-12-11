"""Offline Pellet verification for the versioned training ontology.

This module is a maintainer CLI, not an HTTP dependency. Each invocation parses
one byte snapshot in a fresh Owlready2 World and never saves inferred facts.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import MappingProxyType
from typing import Mapping
from xml.etree import ElementTree as ET

from owlready2 import World, sync_reasoner_pellet
from owlready2.base import OwlReadyInconsistentOntologyError, OwlReadyJavaError

BASE = "http://www.example.org/sports-club-ai#"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XSD = "http://www.w3.org/2001/XMLSchema#"


class VerificationError(RuntimeError):
    """The ontology cannot be reasoned over safely."""


@dataclass(frozen=True)
class ReasoningReport:
    ontology_digest: str
    consistent: bool
    unsatisfiable_classes: tuple[str, ...]
    assertions: Mapping[str, bool]

    @property
    def passed(self) -> bool:
        return self.consistent and not self.unsatisfiable_classes and all(self.assertions.values())

    def as_json(self) -> dict:
        return {
            "ontology_digest": self.ontology_digest,
            "consistent": self.consistent,
            "unsatisfiable_classes": list(self.unsatisfiable_classes),
            "assertions": dict(self.assertions),
            "passed": self.passed,
        }


def _get(world: World, name: str):
    entity = world[BASE + name]
    if entity is None:
        raise VerificationError(f"Ontology is missing required entity: {name}")
    return entity


def _has_type(individual, cls) -> bool:
    return cls in individual.INDIRECT_is_a


def _add_boundary_fixtures(world: World):
    fixtures = (
        ("BoundaryExact", 7, 0.50),
        ("NegativeDays", 6, 0.50),
        ("NegativeRisk", 7, 0.49),
        ("NegativeAbsentRisk", 7, None),
    )
    fixture_ontology = world.get_ontology("urn:sportclubai:pellet-boundary-fixtures")
    root = ET.Element(f"{{{RDF}}}RDF")
    for name, days_value, risk_value in fixtures:
        individual = ET.SubElement(root, f"{{{RDF}}}Description", {f"{{{RDF}}}about": BASE + name})
        ET.SubElement(individual, f"{{{RDF}}}type", {f"{{{RDF}}}resource": BASE + "Client"})
        days = ET.SubElement(
            individual, f"{{{BASE}}}daysSinceLastVisit", {f"{{{RDF}}}datatype": XSD + "integer"}
        )
        days.text = str(days_value)
        if risk_value is not None:
            risk = ET.SubElement(
                individual, f"{{{BASE}}}churnProbability", {f"{{{RDF}}}datatype": XSD + "float"}
            )
            risk.text = f"{risk_value:.2f}"
    fixture_ontology.load(
        fileobj=BytesIO(ET.tostring(root, encoding="utf-8", xml_declaration=True)), only_local=True
    )
    return fixture_ontology


def verify_ontology(path: Path, *, include_boundary_fixtures: bool = False) -> ReasoningReport:
    """Run Pellet over the complete ontology and validate project conclusions.

    `include_boundary_fixtures` adds transient in-memory clients to exercise the
    numeric SWRL rule at its boundary. It is intended for tests, not catalog API
    traffic. The digest always covers the exact bytes parsed from ``path``.
    """
    path = Path(path)
    if not path.is_file():
        raise VerificationError(f"Ontology file does not exist: {path}")
    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    world = World()
    try:
        ontology = world.get_ontology(path.resolve().as_uri()).load(
            fileobj=BytesIO(raw), only_local=True
        )
        reasoning_ontologies = [ontology]
        if include_boundary_fixtures:
            reasoning_ontologies.append(_add_boundary_fixtures(world))

        try:
            sync_reasoner_pellet(reasoning_ontologies, infer_property_values=True, debug=0)
        except OwlReadyInconsistentOntologyError as error:
            raise VerificationError(f"Ontology is inconsistent: {error}") from error
        except OwlReadyJavaError as error:
            raise VerificationError(f"Pellet failed: {error}") from error

        owl_nothing = world["http://www.w3.org/2002/07/owl#Nothing"]
        unsatisfiable = tuple(sorted(
            cls.iri for cls in ontology.classes()
            if cls is not owl_nothing and cls in owl_nothing.descendants()
        ))

        petrov = _get(world, "Petrov")
        volkova = _get(world, "Volkova")
        sidorov = _get(world, "Sidorov")
        smirnov = _get(world, "Smirnov")
        contraindicated = _get(world, "hasContraindicatedExercise")
        strategy = _get(world, "recommendedStrategy")
        squats = _get(world, "squats")
        safe_swap = _get(world, "Strat_SafeExerciseSwap")
        load_adjustment = _get(world, "NeedsLoadAdjustment")
        retention = _get(world, "NeedsRetentionIntervention")

        assertions = {
            "petrov_has_contraindicated_squats": squats in contraindicated[petrov],
            "petrov_safe_exercise_swap": safe_swap in strategy[petrov],
            "volkova_needs_load_adjustment": _has_type(volkova, load_adjustment),
            "sidorov_needs_retention_intervention": _has_type(sidorov, retention),
            "smirnov_needs_retention_intervention": _has_type(smirnov, retention),
            "petrov_no_load_adjustment": not _has_type(petrov, load_adjustment),
            "petrov_no_retention_intervention": not _has_type(petrov, retention),
        }
        if include_boundary_fixtures:
            assertions.update({
                "boundary_7_days_0_50_retention": _has_type(_get(world, "BoundaryExact"), retention),
                "negative_6_days_0_50_no_retention": not _has_type(_get(world, "NegativeDays"), retention),
                "negative_7_days_0_49_no_retention": not _has_type(_get(world, "NegativeRisk"), retention),
                "negative_absent_risk_no_retention": not _has_type(_get(world, "NegativeAbsentRisk"), retention),
            })
        return ReasoningReport(
            ontology_digest=digest,
            consistent=True,
            unsatisfiable_classes=unsatisfiable,
            assertions=MappingProxyType(assertions),
        )
    except VerificationError:
        raise
    except Exception as error:
        raise VerificationError(f"Could not verify ontology: {error}") from error
    finally:
        world.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify OWL 2.2 consequences with Pellet")
    parser.add_argument("ontology", type=Path, help="Path to the complete OWL ontology")
    args = parser.parse_args(argv)
    try:
        report = verify_ontology(args.ontology)
        print(json.dumps(report.as_json(), ensure_ascii=False, sort_keys=True))
        return 0 if report.passed else 1
    except VerificationError as error:
        print(json.dumps({"passed": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
