#!/usr/bin/env python3
"""Measure the real retention page on a disposable, synthetic Compose stack.

Run: scripts/check-isolated-stack.sh .venv/bin/python scripts/measure-retention.py
"""
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx


RUNS = 20
PAGE_SIZE = 50
STAFF = "retention-performance-staff"

SEED_COMMON = '''
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5
import sys
start, end = map(int, sys.argv[1:3])
now = datetime.fromisoformat(sys.argv[3])
def uid(key):
    return uuid5(NAMESPACE_URL, f"sportclubai-retention-benchmark:{key}")
def last_visit(i):
    return now - timedelta(days=i % 25)
'''
SEED_CLIENTS = '''
import os, secrets
from sqlalchemy import select
from backend.clients.auth import Client, StaffClientAccess, password_hash
from backend.clients.db import Session
with Session.begin() as db:
    if start == 0:
        assert db.scalar(select(Client.id).limit(1)) is None, "Benchmark needs an empty database"
        salt = secrets.token_hex(16)
        digest = password_hash(os.environ["DEMO_PASSWORD"], salt)
        db.add(Client(id=uid("staff"), username="retention-performance-staff", role="staff",
                      password_hash=f"{salt}:{digest}"))
        db.flush()
    staff = db.get(Client, uid("staff"))
    db.add_all(Client(id=uid(i), username=f"retention-perf-{i:04}", role="client", data_origin="synthetic_v1",
                      password_hash=staff.password_hash) for i in range(start, end))
    db.flush()
    db.add_all(StaffClientAccess(staff_id=staff.id, client_id=uid(i)) for i in range(start, end))
'''
SEED_TRAINING = '''
from backend.training.db import Session
from backend.training.visit_models import Visit
with Session() as db:
    db.add_all(Visit(id=uid(f"visit:{i}:{j}"), client_id=uid(i), staff_id=uid("staff"),
                     visited_at=last_visit(i)-timedelta(days=j*7), recorded_at=last_visit(i)-timedelta(days=j*7))
               for i in range(start, end) if i % 10 != 0 for j in range(3))
    db.commit()
'''
SEED_ENGAGEMENT = '''
from backend.engagement.clock import make_period_key
from backend.engagement.db import Session
from backend.engagement.models import ActivitySummary, DeliveryPreference
with Session() as db:
    db.add_all(ActivitySummary(client_id=uid(i), last_visit_id=uid(f"visit:{i}:0"),
                              last_visited_at=last_visit(i), absence_period_key=make_period_key(last_visit(i), uid(f"visit:{i}:0")),
                              next_check_at=now+timedelta(days=1), risk_score=(i%10)/10)
               for i in range(start, end) if i % 10 != 0)
    db.add_all(DeliveryPreference(client_id=uid(i), inbox_enabled=True, email_enabled=False)
               for i in range(start, end, 2))
    db.commit()
'''


def compose(*args):
    result = subprocess.run(["docker", "compose", "-p", os.environ["TEST_COMPOSE_PROJECT"], *args],
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"Compose {args[0]} failed with status {result.returncode}")
    return result.stdout


def seed(start, end, snapshot):
    args = [str(start), str(end), snapshot.isoformat()]
    for service, code in (("clients", SEED_CLIENTS), ("training", SEED_TRAINING), ("engagement", SEED_ENGAGEMENT)):
        env = ["-e", "DEMO_PASSWORD"] if service == "clients" else []
        compose("exec", "-T", *env, service, "python", "-c", SEED_COMMON + code, *args)


def sql(statement):
    return compose("exec", "-T", "db", "psql", "-X", "-v", "ON_ERROR_STOP=1", "-U", "clients", "-d",
                   "clients_db", "-Atc", statement).strip()


def log_counts(start):
    logs = compose("logs", "--no-color", "--since", start, "db")
    selects = {service: 0 for service in ("clients", "training", "engagement")}
    for line in logs.splitlines():
        match = re.search(r"\b(clients|training|engagement)@(?:clients|training|engagement)_db\s+LOG:\s+(?:statement|execute [^:]+):\s+(SELECT|WITH)\b(.*)", line)
        if match:
            service, _, tail = match.groups()
            if tail.strip() != "1" and not tail.lstrip().startswith("outbox_events."):
                selects[service] += 1
    service_logs = compose("logs", "--no-color", "--since", start, "clients", "training", "engagement")
    calls = {route: service_logs.count(f'"{method} {route}') for method, route in (
        ("GET", "/internal/v1/auth/session"), ("GET", "/internal/v1/auth/staff/clients"),
        ("POST", "/internal/v1/ml/history-features"), ("GET", "/api/v1/staff/engagement/clients?"),
    )}
    return selects, calls


def measure(web, count):
    def page():
        start = time.perf_counter()
        response = web.get("/api/v1/staff/engagement/clients", params={"limit": PAGE_SIZE})
        elapsed = (time.perf_counter() - start) * 1000
        response.raise_for_status()
        data = response.json()
        assert data["total"] == count and data["has_more"] and len(data["items"]) == PAGE_SIZE
        assert len({row["client_id"] for row in data["items"]}) == PAGE_SIZE
        assert all(row["username"].startswith("retention-perf-") for row in data["items"])
        assert all(result["status"] == "ready" for row in data["items"] for result in row["ml_prediction"].values())
        return elapsed, len(response.content)

    for _ in range(3):
        page()
    start = datetime.now(timezone.utc).isoformat()
    observations = [page() for _ in range(RUNS)]
    selects, calls = log_counts(start)
    assert selects == {"clients": RUNS * 3, "training": RUNS, "engagement": RUNS * 2}, selects
    assert set(calls.values()) == {RUNS}, calls
    latencies, sizes = zip(*observations)
    return {"clients": count, "runs": RUNS, "page_limit": PAGE_SIZE,
            "p50_ms": round(statistics.median(latencies), 2),
            "p95_ms": round(sorted(latencies)[math.ceil(.95 * RUNS)-1], 2),
            "response_bytes": {"min": min(sizes), "max": max(sizes)},
            "sql_selects_per_request": {key: value // RUNS for key, value in selects.items()},
            "http_calls_per_request": {key: value // RUNS for key, value in calls.items()},
            "latencies_ms": [round(value, 2) for value in latencies]}


def main():
    subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "isolated_stack.py"), "--verify"], check=True)
    compose("stop", "celery-beat", "celery-worker")
    compose("--profile", "ml-tools", "run", "--build", "--rm", "--no-deps", "ml-trainer", "python", "-m",
            "backend.ml.train", "--output", "/ml-models", "--seed", "20261218", "--clients", "100")
    sql("ALTER SYSTEM SET log_line_prefix = '%m [%p] %u@%d '")
    sql("ALTER SYSTEM SET log_statement = 'all'")
    sql("SELECT pg_reload_conf()")
    assert sql("SHOW log_statement") == "all"
    snapshot = datetime.now(timezone.utc) - timedelta(minutes=5)
    seed(0, 100, snapshot)
    with httpx.Client(base_url=os.environ["TEST_ORIGIN"], timeout=10.0) as web:
        web.post("/api/v1/auth/login", json={"username": STAFF, "password": os.environ["DEMO_PASSWORD"]}).raise_for_status()
        result = [measure(web, 100)]
        seed(100, 1000, snapshot)
        result.append(measure(web, 1000))
    print(json.dumps({"platform": platform.platform(), "logical_cpus": os.cpu_count(), "results": result}, indent=2))


if __name__ == "__main__":
    main()
