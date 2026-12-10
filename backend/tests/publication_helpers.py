import json
from backend.tests.test_plan_requests import compose


def sql(query):
    script = """
import sys, json
from sqlalchemy import text
from backend.training.db import Session
with Session() as db:
    result = db.execute(text(sys.argv[1]))
    rows = result.mappings().all() if result.returns_rows else []
    db.commit()
    print(json.dumps([dict(row) for row in rows], default=str))
"""
    return json.loads(compose("exec", "-T", "training", "python", "-c", script, query).stdout)


def confirm(client, result, index=0, key="confirm-1"):
    return client.post(
        f"/api/v1/plans/requests/{result['request_id']}/confirm",
        headers={"Idempotency-Key": key}, json={"option_id": result["options"][index]["option_id"]},
    )


def replace_catalog(data):
    script = """
import sys
from pathlib import Path
Path('backend/demo/fixtures.json').write_text(sys.argv[1])
"""
    compose("exec", "-T", "catalog", "python", "-c", script, json.dumps(data))
