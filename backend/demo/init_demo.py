"""One-shot demo initialization: coach, 100 synthetic clients, seed, train models.

Run with:
    docker compose --profile demo up -d
    ML_DEMO_SEED=1 ML_DEMO_PASSWORD=demo123

Idempotent: repeated runs do not duplicate users, clients or events.
"""
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, time
from pathlib import Path
from sqlalchemy import select

# DATABASE_URL требуется при импорте backend.clients.db (создаёт engine).
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://clients:x@db/clients_db")

from backend.clients.auth import Client, StaffClientAccess, password_hash
from backend.clients.db import Session
from backend.demo.seed_ml_clients import Manifest
from backend.ml.synthetic import make_dataset
from backend.ml.train import train_models


MANIFEST_PATH = Path("/tmp/ml-demo.json")
SEED_COUNT = int(os.getenv("SEED_COUNT", "100"))
SEED_SEED = int(os.getenv("SEED_SEED", "20261215"))
SEED_PASSWORD = os.getenv("ML_DEMO_PASSWORD", "")


def _db_url(database: str) -> str:
    base = os.environ["DATABASE_URL"]  # postgresql+psycopg://clients:<pw>@db/clients_db
    return base.replace("clients_db", database)


def _run(args: list[str], database: str | None = None, extra: dict[str, str] | None = None) -> None:
    env = dict(os.environ)
    if database:
        env["DATABASE_URL"] = _db_url(database)
    if extra:
        env.update(extra)
    result = subprocess.run([sys.executable, "-m", *args], env=env, capture_output=True, text=True)
    if result.stdout:
        print(result.stdout, end="")
    if result.returncode != 0:
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr)
        raise SystemExit(f"Command failed: {' '.join(args)}")


def create_coach(db) -> str:
    coach = db.scalar(select(Client).where(Client.username == "coach", Client.role == "staff"))
    if coach is not None:
        print(f"coach уже существует: {coach.id}")
        return str(coach.id)
    if not SEED_PASSWORD:
        raise SystemExit("Задайте ML_DEMO_PASSWORD длиной от 1 до 256 символов")
    salt = os.urandom(16).hex()
    digest = password_hash(SEED_PASSWORD, salt)
    coach = Client(username="coach", role="staff", password_hash=f"{salt}:{digest}")
    db.add(coach)
    db.flush()
    print(f"Создан coach: {coach.id}")
    return str(coach.id)


def main() -> None:
    if os.getenv("ML_DEMO_SEED") != "1":
        raise SystemExit("Требуется ML_DEMO_SEED=1 для учебной загрузки")
    if not SEED_PASSWORD:
        raise SystemExit("Задайте ML_DEMO_PASSWORD")

    with Session.begin() as db:
        coach_id = create_coach(db)

    today = datetime.now(UTC).date()
    as_of = datetime.combine(today, time.min, tzinfo=UTC)
    data = make_dataset(SEED_SEED, SEED_COUNT, as_of, namespace="demo")
    manifest = Manifest(
        seed=SEED_SEED, as_of=as_of, clients=data.clients, coach_id=coach_id,
    )
    manifest.save(MANIFEST_PATH)
    print(f"Манифест: {MANIFEST_PATH} (клиентов={len(data.clients)}, coach={coach_id})")

    _run(["backend.demo.seed_ml_clients", "--manifest", str(MANIFEST_PATH),
          "--count", str(SEED_COUNT), "--seed", str(SEED_SEED)], database="engagement_db")
    _run(["backend.clients.seed_ml_clients", "--manifest", str(MANIFEST_PATH)],
         database="clients_db", extra={"ML_DEMO_PASSWORD": SEED_PASSWORD})
    _run(["backend.training.seed_ml_clients", "--manifest", str(MANIFEST_PATH)],
         database="training_db", extra={"PLAN_CATALOG_SOURCE": "synthetic"})
    _run(["backend.engagement.seed_ml_clients", "--manifest", str(MANIFEST_PATH)],
         database="engagement_db")
    _run(["backend.training.seed_ml_clients", "--manifest", str(MANIFEST_PATH), "--ack"],
         database="training_db", extra={"PLAN_CATALOG_SOURCE": "synthetic"})

    print("Обучение моделей (seed=42) ...")
    metrics = train_models(Path("/ml-models"), seed=42, as_of=as_of, n_clients=500)
    print("Метрики:", metrics)
    print("Готово. Пересоздайте training и engagement, чтобы подхватить модели:")
    print("  docker compose up -d --force-recreate --no-deps training engagement")


if __name__ == "__main__":
    main()
