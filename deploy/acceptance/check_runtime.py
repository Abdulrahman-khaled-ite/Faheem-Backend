"""Verify Core ownership and read availability on a disposable Compose stack."""

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4


DEPLOY = Path(__file__).resolve().parents[1]
ROLES = """
SELECT current_user AS role,
       has_table_privilege('faheem_mvp.current_grades', 'SELECT') AS reads_grades,
       has_table_privilege('faheem_mvp.current_grades', 'INSERT') AS inserts_grades,
       has_table_privilege('faheem_mvp.current_grades', 'UPDATE') AS updates_grades,
       has_table_privilege('faheem_mvp.current_grades', 'DELETE') AS deletes_grades,
       has_schema_privilege('faheem_mvp', 'CREATE') AS creates_schema_objects
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def ready(origin):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            with urlopen(origin + "/api/v1/health/ready", timeout=3) as response:
                if json.load(response) == {"status": "ready"}:
                    return
        except (TimeoutError, URLError):
            pass
        time.sleep(1)
    raise RuntimeError("Core readiness through Nginx timed out.")


def results(origin, token):
    request = Request(origin + "/api/v1/student/results", headers={"Authorization": f"Bearer {token}"})
    with urlopen(request, timeout=5) as response:
        return json.load(response)["attempts"]


def verify(compose, project):
    compose("build", "migrate", "ingestion", "guides")
    compose("up", "--no-build", "--detach", "--wait", "--wait-timeout", "100", "nginx", "ingestion", "guides")
    port = compose("port", "nginx", "8080", capture=True)
    require(port.startswith("127.0.0.1:"), "The synthetic gateway must be restricted to loopback.")
    origin = "http://" + port
    ready(origin)

    for service in ("postgres", "redis", "ingestion", "guides"):
        container = compose("ps", "-q", service, capture=True)
        metadata = subprocess.check_output([
            "docker", "inspect", "--format", "{{json .NetworkSettings}}", container,
        ], text=True)
        network = json.loads(metadata)
        expected = "services" if service in {"ingestion", "guides"} else "data"
        require(set(network["Networks"]) == {f"{project}_{expected}"} and not any(network["Ports"].values()),
                f"{service} must stay on its internal network without published ports.")
    for name in ("data", "services"):
        internal = subprocess.check_output([
            "docker", "network", "inspect", "--format", "{{.Internal}}", f"{project}_{name}",
        ], text=True).strip()
        require(internal == "true", f"The {name} network must be internal.")

    web = ("exec", "-T", "web")
    run = ("run", "--rm", "--no-deps", "-T")
    probe = f"import json; from apps.mvp.support import one; print(json.dumps(one({ROLES!r})))"
    for invocation, role, writes in ((web, "faheem_web", False), ((*run, "scheduler"), "faheem_worker", True)):
        row = json.loads(compose(*invocation, "python", "manage.py", "shell", "-v", "0", "-c", probe, capture=True))
        require(row == {"role": role, "reads_grades": True, "inserts_grades": writes, "updates_grades": writes,
                        "deletes_grades": writes, "creates_schema_objects": False}, f"Unexpected grants for {role}.")

    service_probe = """
import httpx
for endpoint in ('http://ingestion:8080/v1/extract', 'http://guides:8080/v1/guide'):
    response = httpx.post(endpoint, json={}, timeout=5)
    if response.status_code != 403:
        raise RuntimeError(f'Unexpected response {response.status_code} for an unsigned request to {endpoint}.')
"""
    compose(*run, "scheduler", "python", "-c", service_probe)
    compose(*run, "--volume", f"{DEPLOY / 'acceptance'}:/fixtures:ro", "scheduler",
            "python", "/fixtures/seed_load.py", "--database", "faheem_runtime_test", "--students", "1",
            "--tokens", "/srv/faheem/var/private/runtime-tokens.json")
    token, = json.loads(compose(*web, "cat", "/srv/faheem/var/private/runtime-tokens.json", capture=True))
    before = results(origin, token)
    require(len(before) == 6 and all(row["version"] == 1 and row["final_mark"] is not None for row in before),
            "Expected six published synthetic marks through the Web role.")
    compose("stop", "ingestion", "guides")
    require(results(origin, token) == before, "Private-service outages changed the published marks response.")
    print("Compose runtime isolation, database ownership and published-mark availability passed.")


def main():
    project = "faheem-runtime-test-" + uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix=project) as directory:
        root = Path(directory)
        core = root / "core.env"
        core.write_text("\n".join((
            "SECRET_KEY=synthetic-compose-runtime-check-only", "DEBUG=False", "ALLOWED_HOSTS=127.0.0.1",
            "FAHEEM_ACADEMIC_READS=True", "FAHEEM_POLICY_ACTIVATION=True", "FAHEEM_OPEN_ACADEMIC_YEAR=2024",
        )) + "\n", encoding="ascii")
        secrets = root / "secrets"
        secrets.mkdir()
        override = root / "isolated.yaml"
        override.write_text("services:\n" + "".join(
            f"  {service}:\n    image: {project}/core\n"
            for service in ("migrate", "web", "scheduler", "marks-worker", "guides-worker")
        ), encoding="ascii")
        env = dict(os.environ, FAHEEM_CORE_ENV=str(core), FAHEEM_SECRETS_DIR=str(secrets),
                   FAHEEM_PORT="0", DB_DATABASE="faheem_runtime_test", FAHEEM_MIGRATE_DB_PASSWORD="synthetic-migrate",
                   FAHEEM_WEB_DB_PASSWORD="synthetic-web", FAHEEM_WORKER_DB_PASSWORD="synthetic-worker",
                   FAHEEM_INGESTION_TOKEN="synthetic-ingestion", FAHEEM_GUIDE_TOKEN="synthetic-guides")
        base = ["docker", "compose", "--project-name", project, "--env-file", str(core),
                "-f", str(DEPLOY / "compose.yaml"), "-f", str(override)]

        def compose(*args, capture=False):
            run = subprocess.run([*base, *args], env=env, text=True, check=True, stdout=subprocess.PIPE if capture else None)
            return run.stdout.strip() if capture else None

        try:
            verify(compose, project)
        finally:
            compose("down", "--volumes", "--remove-orphans", "--rmi", "local")


if __name__ == "__main__":
    main()
