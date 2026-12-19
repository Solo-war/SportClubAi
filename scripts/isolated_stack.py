"""Run local acceptance checks with disposable Compose resources and synthetic data."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
from uuid import uuid4

PREFIX = "sportclubai-audit-test-"
MARKER = "org.sportclubai.audit-test"
VOLUMES = ("clients_data", "frontend_dist", "ml_models", "demo_manifest")


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).splitlines()


def project_resources(project):
    label = f"label=com.docker.compose.project={project}"
    return (
        docker("ps", "-aq", "--filter", label),
        docker("network", "ls", "-q", "--filter", label),
        sorted(set(docker("volume", "ls", "-q", "--filter", label)) | {
            volume for volume in docker("volume", "ls", "-q") if volume.startswith(project + "_")
        }),
    )


def owned_volumes(project, marker, volumes):
    if not re.fullmatch(PREFIX + r"[a-z0-9]+", project) or not re.fullmatch(r"[a-f0-9]{32}", marker):
        return False
    for volume in volumes:
        if volume not in {f"{project}_{name}" for name in VOLUMES}:
            return False
        labels = json.loads(docker("volume", "inspect", "--format", "{{json .Labels}}", volume)[0]) or {}
        if labels.get(MARKER) != marker or labels.get("com.docker.compose.project") != project:
            return False
    return True


def verify(project, marker):
    if not re.fullmatch(PREFIX + r"[a-z0-9]+", project) or not re.fullmatch(r"[a-f0-9]{32}", marker):
        return False
    volumes = project_resources(project)[2]
    return f"{project}_clients_data" in volumes and owned_volumes(project, marker, volumes)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def main():
    if sys.argv[1:] == ["--verify"]:
        return 0 if verify(os.getenv("TEST_COMPOSE_PROJECT", ""), os.getenv("AUDIT_TEST_MARKER", "")) else 1
    if len(sys.argv) < 2:
        print("Usage: scripts/check-isolated-stack.sh COMMAND [ARG ...]", file=sys.stderr)
        return 2
    project = os.getenv("TEST_COMPOSE_PROJECT") or PREFIX + uuid4().hex[:12]
    marker = uuid4().hex
    if not re.fullmatch(PREFIX + r"[a-z0-9]+", project) or any(project_resources(project)):
        print("Refusing existing or non-test Compose project", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="sportclubai-test-") as temporary:
        override = Path(temporary) / "labels.json"
        override.write_text(json.dumps({"volumes": {
            name: {"labels": {MARKER: marker}} for name in VOLUMES
        }}))
        env = {**os.environ, **{key: uuid4().hex for key in (
            "POSTGRES_PASSWORD", "TRAINING_DB_PASSWORD", "ENGAGEMENT_DB_PASSWORD",
            "SERVICE_KEY", "DEMO_PASSWORD", "ML_DEMO_PASSWORD",
        )}, "COMPOSE_FILE": os.pathsep.join(["compose.yaml", str(override)]), "COMPOSE_PROFILES": "",
            "COMPOSE_PROJECT_NAME": project, "TEST_COMPOSE_PROJECT": project,
            "AUDIT_TEST_MARKER": marker, "PLAN_CATALOG_SOURCE": "synthetic",
            "LOAD_ADJUSTMENT_POLICY": "demo", "COOKIE_SECURE": "false",
            "ENGAGEMENT_BEAT_INTERVAL_SECONDS": "2", "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1", "WEB_PORT": free_port(), "MAILPIT_PORT": free_port()}
        while env["WEB_PORT"] == env["MAILPIT_PORT"]:
            env["MAILPIT_PORT"] = free_port()
        env["TEST_ORIGIN"] = env["PUBLIC_ORIGIN"] = f"http://127.0.0.1:{env['WEB_PORT']}"
        env["MAILPIT_ORIGIN"] = f"http://127.0.0.1:{env['MAILPIT_PORT']}"
        env.pop("LIVE_ENGAGEMENT_ORIGIN", None)
        command = ["docker", "compose", "-p", project]
        print(f"Test project {project}, origin {env['TEST_ORIGIN']}", flush=True)
        try:
            subprocess.run([*command, "up", "-d", "--wait", "--build"], env=env, check=True)
            if not verify(project, marker):
                raise RuntimeError("Test ownership verification failed")
            return subprocess.run(sys.argv[1:], env=env).returncode
        finally:
            # Include volumes made by opt-in demo profiles during the test command.
            if owned_volumes(project, marker, project_resources(project)[2]):
                subprocess.run([*command, "--profile", "demo", "--profile", "ml-tools", "down", "-v"], env=env, check=True)
            else:
                raise RuntimeError("Cleanup refused: unexpected volume ownership")


if __name__ == "__main__":
    sys.exit(main())
