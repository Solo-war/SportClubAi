"""Versioned templates; fixture data is available only in explicit demo mode."""

import json
import os
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from backend.common import ApiError
from backend.plan_contract import TemplateCatalog


DEFAULT_TEMPLATE_PATH = Path(__file__).parent / "data" / "templates.json"
EDUCATIONAL_TEMPLATE_PATH = Path(__file__).parents[1] / "demo" / "owl" / "templates.json"


def configured_template_path(path: Path) -> Path:
    if path != DEFAULT_TEMPLATE_PATH:
        return path
    configured = Path(os.environ.get("TRAINING_TEMPLATE_PATH", DEFAULT_TEMPLATE_PATH))
    educational = os.environ.get("OWL_EDUCATIONAL_PROFILE") == "1"
    if educational != (configured.resolve() == EDUCATIONAL_TEMPLATE_PATH.resolve()):
        raise TemplateLoadError("Educational profile and template path must match")
    if not educational and configured.resolve() != DEFAULT_TEMPLATE_PATH.resolve():
        raise TemplateLoadError("Custom template path requires a configured educational profile")
    return configured


class TemplateLoadError(RuntimeError):
    """The configured production template catalog is invalid or unapproved."""


def load_templates(
    path: Path = DEFAULT_TEMPLATE_PATH,
    exercise_iris: set[str] | None = None,
    source: str | None = None,
) -> TemplateCatalog:
    configured_source = os.environ.get("PLAN_CATALOG_SOURCE", "") if source is None else source
    if configured_source == "synthetic":
        if os.environ.get("OWL_EDUCATIONAL_PROFILE") == "1":
            raise TemplateLoadError("Synthetic and educational OWL sources cannot be mixed")
        from backend.catalog.main import demo_data

        return TemplateCatalog.model_validate(demo_data()["templates"])

    templates, digest = _read_production(configured_template_path(path))
    template_iris = _exercise_iris(templates)
    if template_iris and exercise_iris is None:
        raise TemplateLoadError("Production template exercise IRIs require catalog validation")
    unknown = template_iris - (exercise_iris or set())
    if unknown:
        raise TemplateLoadError(f"Templates contain unknown exercise IRI(s): {', '.join(sorted(unknown))}")
    return templates.model_copy(update={"template_version": f"{templates.template_version}:{digest}"})


def load_template_version(path: Path = DEFAULT_TEMPLATE_PATH, source: str | None = None) -> str:
    configured_source = os.environ.get("PLAN_CATALOG_SOURCE", "") if source is None else source
    if configured_source == "synthetic":
        if os.environ.get("OWL_EDUCATIONAL_PROFILE") == "1":
            raise TemplateLoadError("Synthetic and educational OWL sources cannot be mixed")
        from backend.catalog.main import demo_data

        return demo_data()["templates"]["template_version"]
    templates, digest = _read_production(configured_template_path(path))
    return f"{templates.template_version}:{digest}"


def template_exercise_iris(path: Path = DEFAULT_TEMPLATE_PATH) -> set[str]:
    templates, _ = _read_production(configured_template_path(path))
    return _exercise_iris(templates)


def _exercise_iris(templates: TemplateCatalog) -> set[str]:
    return {
        iri for entry in templates.entries
        for slot in entry.session_template.slots
        for iri in (*slot.exercise_pool_iris, *slot.replacement_pool_iris)
    }


def runtime_templates(application) -> TemplateCatalog:
    error = getattr(application.state, "template_error", None)
    if error is not None:
        if isinstance(error, ApiError):
            raise error
        raise ApiError(503, "TEMPLATE_CATALOG_INVALID", "Каталог шаблонов временно недоступен") from error
    templates = getattr(application.state, "templates", None)
    if templates is None:
        raise ApiError(503, "TEMPLATE_CATALOG_INVALID", "Каталог шаблонов временно недоступен")
    return templates


def _read_production(path: Path):
    template_path = Path(path)
    if not template_path.is_file():
        raise TemplateLoadError(f"Production template file does not exist: {template_path}")
    try:
        raw_bytes = template_path.read_bytes()
        raw = json.loads(raw_bytes.decode("utf-8"))
        templates = TemplateCatalog.model_validate(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError, TypeError, ValueError) as error:
        raise TemplateLoadError(f"Invalid production templates: {error}") from error
    if not isinstance(raw, dict) or set(raw) != {"template_version", "entries"}:
        raise TemplateLoadError("Production templates must contain only template_version and entries")
    return templates, sha256(raw_bytes).hexdigest()
