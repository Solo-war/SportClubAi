"""Initialize an opt-in demo from a persistent, signed manifest."""

import argparse
import os
import subprocess
import sys
from datetime import UTC, datetime, time
from fcntl import LOCK_EX, flock
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

import httpx
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from backend.common import internal_headers
from backend.demo.seed_ml_clients import Manifest
from backend.ml.contracts import HISTORY_FEATURE_NAMES, REPLACEMENT_SCHEMA_VERSION, ReplacementFeatures
from backend.ml.inference import load_model
from backend.ml.synthetic import make_dataset
from backend.plan_contract import SYNTHETIC_CATALOG_SOURCE


MANIFEST_PATH = Path("/demo-state/manifest.json")
MODEL_FEATURES = {
    "behavior": list(HISTORY_FEATURE_NAMES),
    "risk": list(HISTORY_FEATURE_NAMES),
    "replacement": list(ReplacementFeatures.model_fields),
}
LEGACY_REPLACEMENT_FEATURES = ["duration_distance", "level_distance", "candidate_minutes", "max_minutes"]
RECOVER_MANIFEST = "Восстановите подписанный манифест этого стенда из резервной копии."


def _run(*args: str) -> None:
    # Each child uses its own database configuration and receives credentials only through its environment.
    result = subprocess.run([sys.executable, "-m", *args], capture_output=True, text=True)
    if result.returncode:
        message = result.stderr.strip()
        if message and "\n" not in message and not message.startswith("Traceback"):
            print(message, file=sys.stderr)
        raise SystemExit(f"Ошибка учебной загрузки: {args[0]}")
    print(result.stdout, end="")


def _manifest(db, path: Path, seed: int, count: int) -> Manifest:
    from backend.clients.auth import Client

    if path.exists() or path.is_symlink():
        try:
            manifest = Manifest.load(path)
        except (OSError, ValueError, TypeError, AttributeError, RecursionError, SystemExit):
            raise SystemExit(f"Манифест повреждён или изменён SERVICE_KEY. {RECOVER_MANIFEST}") from None
        if manifest.seed != seed or len(manifest.clients) != count:
            raise SystemExit("Манифест уже существует с другими параметрами SEED_SEED или SEED_COUNT")
        return manifest

    as_of = datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)
    data = make_dataset(seed, count, as_of, namespace="demo")
    clients = data.clients
    reserved_names = [f"ml-demo-{index:03d}" for index in range(1, 101)]
    occupied = db.scalar(select(Client.username).where(or_(
        Client.username.in_(reserved_names), Client.id.in_([client.client_id for client in clients]),
    )).order_by(Client.username).limit(1))
    if occupied is not None:
        name = f"Имя {occupied}" if occupied in reserved_names else "UUID клиента"
        raise SystemExit(f"{name} уже занято, манифест отсутствует. {RECOVER_MANIFEST}")
    return Manifest(seed=seed, as_of=as_of, clients=clients, generator_version=data.generator_version)


def _initialize_clients(path: Path, seed: int, count: int, password: str) -> Manifest:
    from backend.clients.auth import Client, password_hash
    from backend.clients.db import Session
    from backend.clients.seed_ml_clients import seed_accounts

    try:
        with Session.begin() as db:
            manifest = _manifest(db, path, seed, count)
            coach = db.scalar(select(Client).where(Client.username == "coach"))
            if coach is not None and (coach.role != "staff" or manifest.coach_id not in (None, coach.id)):
                raise SystemExit("Имя coach уже занято аккаунтом, который не соответствует манифесту")
            if coach is not None:
                print("У существующего сотрудника coach сохранён прежний пароль.")
            if coach is None and manifest.coach_id is not None:
                if manifest.ingested or db.get(Client, manifest.coach_id) is not None:
                    raise SystemExit("Аккаунт coach не соответствует сохранённому манифесту")

            if manifest.coach_id is None:
                manifest.coach_id = coach.id if coach is not None else uuid4()
                # Persist the identities and date before the Clients transaction can commit.
                manifest.save(path)
            if coach is None:
                salt = os.urandom(16).hex()
                digest = password_hash(password, salt)
                db.add(Client(id=manifest.coach_id, username="coach", role="staff", password_hash=f"{salt}:{digest}"))
                db.flush()
            created = seed_accounts(db, manifest, password)
    except IntegrityError:
        raise SystemExit("Имя или UUID уже заняты, запись Clients отменена") from None
    print(f"Clients: создано {created}, учебная дата {manifest.as_of.date().isoformat()}")
    return manifest


def _legacy_replacement(model) -> bool:
    return model is not None and (
        model["schema_version"] == 1 and model["feature_names"] in (LEGACY_REPLACEMENT_FEATURES, MODEL_FEATURES["replacement"])
        or model["schema_version"] == 2 and model["feature_names"] == MODEL_FEATURES["replacement"]
    )


def _ensure_models(directory: Path, as_of: datetime) -> None:
    missing = []
    for kind, features in MODEL_FEATURES.items():
        path = directory / f"{kind}.json"
        if not path.exists() and not path.is_symlink():
            missing.append(path.name)
            continue
        try:
            model = load_model(path, kind)
        except RecursionError:
            model = None
        legacy = kind == "replacement" and _legacy_replacement(model)
        if (model is None or (model["feature_names"] != features and not legacy)
                or (kind == "replacement" and not legacy and model["schema_version"] != REPLACEMENT_SCHEMA_VERSION)):
            raise SystemExit(f"Модель {kind} недоступна. Восстановите её отдельной командой обучения.")
        if legacy:
            print("Сохранена прежняя модель замен; используется резервная сортировка.")

    if not missing:
        return

    from backend.ml.train import train_models

    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as staging:
        staging = Path(staging)
        train_models(staging, seed=42, as_of=as_of, n_clients=500)
        if len(missing) == len(MODEL_FEATURES):
            missing.insert(0, "metrics.json")
        for name in missing:
            try:
                os.link(staging / name, directory / name)
            except FileExistsError:
                # A manual training run may have published an artifact while this run was training.
                continue


def _require_synthetic_sources() -> None:
    if os.getenv("PLAN_CATALOG_SOURCE") != SYNTHETIC_CATALOG_SOURCE or os.getenv("OWL_EDUCATIONAL_PROFILE") == "1":
        raise SystemExit("Для учебной загрузки требуется PLAN_CATALOG_SOURCE=synthetic без профиля OWL")
    for service, path, headers, expected in (
        ("Catalog", "/health/ready", {}, {"status": "ready", "source": SYNTHETIC_CATALOG_SOURCE}),
        ("Training", "/internal/v1/training/plan-source", internal_headers(), {"source": SYNTHETIC_CATALOG_SOURCE}),
    ):
        try:
            response = httpx.get(os.environ[f"{service.upper()}_URL"].rstrip("/") + path,
                                 headers=headers, timeout=5, trust_env=False)
            if service == "Training" and response.status_code in (401, 403):
                raise SystemExit("Training отклонил SERVICE_KEY; проверьте настройки сервисов")
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, dict) and all(payload.get(key) == value for key, value in expected.items()):
                continue
        except (httpx.HTTPError, httpx.InvalidURL, KeyError, ValueError):
            pass
        raise SystemExit(f"{service} не подтвердил готовность с источником synthetic")


def main() -> None:
    if os.getenv("ML_DEMO_SEED") != "1":
        raise SystemExit("Требуется ML_DEMO_SEED=1 для учебной загрузки")
    password = os.getenv("ML_DEMO_PASSWORD", "")
    if not 1 <= len(password) <= 256:
        raise SystemExit("Задайте ML_DEMO_PASSWORD длиной от 1 до 256 символов")
    if not os.getenv("SERVICE_KEY"):
        raise SystemExit("Задайте SERVICE_KEY")
    try:
        count = int(os.getenv("SEED_COUNT", "100"))
        seed = int(os.getenv("SEED_SEED", "20261215"))
    except ValueError:
        raise SystemExit("SEED_COUNT и SEED_SEED должны быть целыми числами") from None
    if not 1 <= count <= 100:
        raise SystemExit("SEED_COUNT должен быть от 1 до 100")

    _require_synthetic_sources()

    from backend.engagement.db import Session
    from backend.engagement.seed_ml_clients import check_campaigns

    with MANIFEST_PATH.with_suffix(".lock").open("a") as lock:
        flock(lock, LOCK_EX)
        with Session() as db:
            check_campaigns(db)
        manifest = _initialize_clients(MANIFEST_PATH, seed, count, password)
        args = ("--manifest", str(MANIFEST_PATH))
        _run("backend.training.seed_ml_clients", *args)
        _run("backend.engagement.seed_ml_clients", *args)
        _run("backend.training.seed_ml_clients", *args, "--ack")
        _ensure_models(Path(os.getenv("ML_MODEL_DIR", "/ml-models")), manifest.as_of)


def _check_service_models(service: str) -> None:
    if service == "training":
        from backend.training.ml_replacement import load_replacement_model

        endpoint = f"/internal/v1/clients/{UUID(int=0)}/active-plan-summary"
        headers = internal_headers()
        available = load_replacement_model() is not None
        if not available:
            legacy = load_model(Path(os.getenv("ML_MODEL_DIR", "/ml-models")) / "replacement.json", "replacement")
            if _legacy_replacement(legacy):
                available = True
                print("Прежняя модель замен сохранена; используется резервная сортировка.")
    else:
        from backend.engagement.ml_predictions import _load

        endpoint = "/health/ready"
        headers = {}
        directory = Path(os.getenv("ML_MODEL_DIR", "/ml-models"))
        available = all(_load(directory, kind) is not None for kind in ("behavior", "risk"))

    try:
        response = httpx.get(f"http://127.0.0.1:8000{endpoint}", headers=headers, timeout=5, trust_env=False)
        response.raise_for_status()
    except httpx.HTTPError:
        raise SystemExit(f"API сервиса {service} недоступен") from None
    if not available:
        raise SystemExit(f"Модели сервиса {service} недоступны")
    print(f"Модели сервиса {service} доступны")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-models", choices=("training", "engagement"))
    options = parser.parse_args()
    if options.check_models:
        _check_service_models(options.check_models)
    else:
        main()
