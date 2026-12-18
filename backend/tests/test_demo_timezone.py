import json
import os
import subprocess


def test_demo_services_receive_configured_club_timezone():
    env = os.environ | {
        "CLUB_TIMEZONE": "America/New_York", "PLAN_CATALOG_SOURCE": "owl", "SERVICE_KEY": "test-key",
        "POSTGRES_PASSWORD": "test-password", "TRAINING_DB_PASSWORD": "test-password",
        "ENGAGEMENT_DB_PASSWORD": "test-password",
    }
    result = subprocess.run(
        ["docker", "compose", "--env-file", "/dev/null", "--profile", "demo", "--profile", "ml-tools",
         "config", "--format", "json"],
        env=env, check=True, capture_output=True, text=True,
    )
    services = json.loads(result.stdout)["services"]
    for service in ("demo-init", "ml-trainer"):
        assert services[service]["environment"]["CLUB_TIMEZONE"] == "America/New_York"
    assert services["demo-init"]["environment"]["PLAN_CATALOG_SOURCE"] == "owl"
