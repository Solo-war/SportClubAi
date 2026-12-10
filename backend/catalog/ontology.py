from io import BytesIO
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from owlready2 import World


class CatalogLoadError(RuntimeError):
    """The configured ontology cannot safely serve catalog facts."""


@dataclass(frozen=True)
class ExerciseFact:
    exercise_iri: str
    focus: str
    duration_minutes: int
    difficulty: int | None
    contraindicated_for: frozenset[str]
    is_catalog_verified: bool | None


@dataclass(frozen=True)
class OntologySnapshot:
    ontology_version: str
    exercise_by_iri: Mapping[str, ExerciseFact]
    limitation_by_iri: Mapping[str, str]


def _one(value, label, iri):
    if value is None:
        return None
    values = list(value) if isinstance(value, (list, tuple)) else [value]
    if not values:
        return None
    if len(values) != 1:
        raise CatalogLoadError(f"Expected one {label} value for {iri}")
    return values[0]


def load_snapshot(path: Path) -> OntologySnapshot:
    path = Path(path)
    if not path.is_file():
        raise CatalogLoadError(f"Ontology file does not exist: {path}")

    raw = path.read_bytes()
    world = World()
    try:
        ontology = world.get_ontology(path.resolve().as_uri()).load(fileobj=BytesIO(raw), only_local=True)
        exercise_class = ontology.search_one(iri="http://www.example.org/sports-club-ai#Exercise")
        limitation_class = ontology.search_one(iri="http://www.example.org/sports-club-ai#MedicalLimitation")
        if exercise_class is None or limitation_class is None:
            raise CatalogLoadError("Ontology lacks Exercise or MedicalLimitation class")

        namespace = "http://www.example.org/sports-club-ai#"
        required_properties = (
            "exerciseFocus", "exerciseDurationMin", "exerciseDifficulty", "isCatalogVerified", "contraindicatedFor",
        )
        missing_properties = [name for name in required_properties if world.search_one(iri=namespace + name) is None]
        if missing_properties:
            raise CatalogLoadError("Ontology lacks required properties: " + ", ".join(missing_properties))

        limitation_individuals = {individual.iri: individual for individual in limitation_class.instances()}
        if not limitation_individuals:
            raise CatalogLoadError("Ontology has no limitation individuals")

        individuals = {individual.iri: individual for individual in exercise_class.instances()}

        exercises = {}
        for iri, individual in individuals.items():
            focus = _one(getattr(individual, "exerciseFocus", None), "exerciseFocus", iri)
            duration = _one(getattr(individual, "exerciseDurationMin", None), "exerciseDurationMin", iri)
            difficulty = _one(getattr(individual, "exerciseDifficulty", None), "exerciseDifficulty", iri)
            verified = _one(getattr(individual, "isCatalogVerified", None), "isCatalogVerified", iri)
            if not isinstance(focus, str) or not focus.strip():
                raise CatalogLoadError(f"Exercise has no focus: {iri}")
            if not isinstance(duration, int) or isinstance(duration, bool) or duration <= 0:
                raise CatalogLoadError(f"Exercise has invalid duration: {iri}")
            if difficulty is not None and (not isinstance(difficulty, int) or isinstance(difficulty, bool)):
                raise CatalogLoadError(f"Exercise has invalid difficulty: {iri}")
            if verified is not None and not isinstance(verified, bool):
                raise CatalogLoadError(f"Exercise has invalid catalog verification flag: {iri}")
            conflict_values = list(individual.contraindicatedFor)
            if any(not hasattr(item, "iri") for item in conflict_values):
                raise CatalogLoadError(f"Exercise has an unresolved contraindication IRI: {iri}")
            conflicts = frozenset(item.iri for item in conflict_values)
            if any(item not in limitation_individuals for item in conflicts):
                raise CatalogLoadError(f"Exercise has an invalid contraindication IRI: {iri}")
            exercises[iri] = ExerciseFact(
                exercise_iri=iri, focus=focus, duration_minutes=duration, difficulty=difficulty,
                contraindicated_for=conflicts, is_catalog_verified=verified,
            )
        if not exercises:
            raise CatalogLoadError("Ontology has no exercise individuals")

        limitations = {iri: str(individual.name) for iri, individual in limitation_individuals.items()}
        return OntologySnapshot(
            ontology_version=sha256(raw).hexdigest(),
            exercise_by_iri=MappingProxyType(exercises),
            limitation_by_iri=MappingProxyType(limitations),
        )
    except CatalogLoadError:
        raise
    except Exception as error:
        raise CatalogLoadError(f"Could not load ontology: {error}") from error
    finally:
        world.close()
