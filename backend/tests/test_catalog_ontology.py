from hashlib import sha256
from pathlib import Path

import pytest


OWL = Path(__file__).parents[1].parent / "AI_Trainer_Implementation_Context_Consolidated" / "ontology" / "sports_club_ai_v2_2.owl"
BASE = "http://www.example.org/sports-club-ai#"


def test_owl_seven_exercises_and_known_conflicts():
    from backend.catalog.ontology import load_snapshot

    snapshot = load_snapshot(OWL)

    assert len(snapshot.exercise_by_iri) == 7
    assert len(snapshot.limitation_by_iri) == 3
    assert snapshot.ontology_version == sha256(OWL.read_bytes()).hexdigest()
    assert snapshot.exercise_by_iri[BASE + "pushups"].is_catalog_verified is None
    assert snapshot.exercise_by_iri[BASE + "squats"].contraindicated_for == frozenset({BASE + "KneeInjury"})
    assert snapshot.exercise_by_iri[BASE + "burpees_hiit"].contraindicated_for == frozenset(
        {BASE + "KneeInjury", BASE + "Hypertension"}
    )
    with pytest.raises(TypeError):
        snapshot.exercise_by_iri["urn:new"] = snapshot.exercise_by_iri[BASE + "squats"]


@pytest.mark.parametrize("contents", [None, b"not an OWL document"])
def test_invalid_ontology_fails_closed(tmp_path, contents):
    from backend.catalog.ontology import CatalogLoadError, load_snapshot

    path = tmp_path / "bad.owl"
    if contents is not None:
        path.write_bytes(contents)
    with pytest.raises(CatalogLoadError):
        load_snapshot(path)


def test_undeclared_contraindication_target_fails_closed(tmp_path):
    from backend.catalog.ontology import CatalogLoadError, load_snapshot

    contents = OWL.read_bytes().replace(
        b'<contraindicatedFor rdf:resource="http://www.example.org/sports-club-ai#KneeInjury"/>',
        b'<contraindicatedFor rdf:resource="http://www.example.org/sports-club-ai#UnknownLimitation"/>',
        1,
    )
    path = tmp_path / "unknown-limitation.owl"
    path.write_bytes(contents)

    with pytest.raises(CatalogLoadError, match="contraindication"):
        load_snapshot(path)
