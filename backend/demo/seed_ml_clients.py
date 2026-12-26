"""Prepare the signed manifest in Engagement. Each subsequent command owns one database."""
from argparse import ArgumentParser
from datetime import UTC, date, datetime, time, timedelta
import hmac
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field

from backend.ml.synthetic import SyntheticClient, make_dataset


class Manifest(BaseModel):
    data_source: Literal["synthetic_v1"] = "synthetic_v1"
    generator_version: str | None = None
    seed: int
    as_of: AwareDatetime
    clients: list[SyntheticClient] = Field(min_length=1, max_length=100)
    coach_id: UUID | None = None
    events: list[dict[str, str]] | None = None
    ingested: bool = False

    @property
    def created_at(self):
        return self.as_of - timedelta(days=181)

    def save(self, path: Path):
        data = self.model_dump(mode="json")
        if self.generator_version is None:
            data.pop("generator_version")
        data["signature"] = _signature(data)
        with NamedTemporaryFile("w", dir=path.parent, delete=False) as file:
            json.dump(data, file, ensure_ascii=False)
        os.replace(file.name, path)

    @classmethod
    def load(cls, path: Path):
        data = json.loads(path.read_text())
        if not hmac.compare_digest(data.pop("signature", ""), _signature(data)):
            raise SystemExit("Повреждён манифест или изменён SERVICE_KEY")
        return cls.model_validate(data)


def _signature(data):
    # The shared volume carries both identity and delivery acknowledgements between services.
    body = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hmac.digest(os.environ["SERVICE_KEY"].encode(), body, "sha256").hex()


def parser():
    if os.getenv("ML_DEMO_SEED") != "1":
        raise SystemExit("Требуется ML_DEMO_SEED=1")
    args = ArgumentParser()
    args.add_argument("--manifest", type=Path, required=True)
    return args


def main():
    args = parser()
    args.add_argument("--count", type=int, default=100)
    args.add_argument("--seed", type=int, default=20261215)
    args.add_argument("--as-of", type=date.fromisoformat, help="Фиксированная дата UTC в формате ГГГГ-ММ-ДД")
    options = args.parse_args()
    if not 1 <= options.count <= 100:
        args.error("--count: 1..100")
    today = datetime.now(UTC).date()
    if options.as_of and not date.min + timedelta(days=181) <= options.as_of <= today:
        args.error("Дата должна вмещать историю и не быть в будущем")

    from backend.engagement.db import Session
    from backend.engagement.seed_ml_clients import check_campaigns

    with Session() as db:
        check_campaigns(db)
    if options.manifest.exists():
        manifest = Manifest.load(options.manifest)
        if (manifest.seed != options.seed or len(manifest.clients) != options.count
                or options.as_of and manifest.as_of.date() != options.as_of):
            raise SystemExit("Манифест уже существует с другими параметрами")
        manifest.coach_id, manifest.events, manifest.ingested = None, None, False
    else:
        as_of = datetime.combine(options.as_of or today, time.min, tzinfo=UTC)
        data = make_dataset(options.seed, options.count, as_of, namespace="demo")
        manifest = Manifest(seed=options.seed, as_of=as_of, clients=data.clients, generator_version=data.generator_version)
    manifest.save(options.manifest)
    print(f"{manifest.data_source}, seed={manifest.seed}, as_of={manifest.as_of.isoformat()}, клиентов={len(manifest.clients)}")


if __name__ == "__main__":
    main()
