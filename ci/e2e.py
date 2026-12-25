#!/usr/bin/env python3
"""E2E: import Allure fixture into a dedicated Test IT CI project."""
from __future__ import annotations

import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

MAX_ATTEMPTS = 15
BACKOFF_MS = (1000, 2000) + (4000,) * 12
NETWORK_MARKERS = (
    "connection reset",
    "connection aborted",
    "connection refused",
    "broken pipe",
    "timed out",
    "timeout",
    "temporarily unavailable",
    "network is unreachable",
    "remote end closed",
    "eof occurred",
    "protocolerror",
    "maxretryerror",
    "urlerror",
    "sslerror",
)

ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / "allure-results"
EXPECTED = {
    "e2e-passed": {"name": "E2E passed with steps", "outcome": "Passed"},
    "e2e-failed": {"name": "E2E failed", "outcome": "Failed"},
    "e2e-skipped": {"name": "E2E skipped", "outcome": "Skipped"},
    "e2e-links": {"name": "E2E short links and work item", "outcome": "Passed"},
}
LINK_PATTERNS = {
    "issue": "https://jira.example/browse/{}",
    "tms": "https://tms.example/workItems/{}",
}
WI_NAME = "E2E Importer Case"


def env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} is required")
    return value


def is_transient(error: BaseException) -> bool:
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, urllib.error.HTTPError):
            return False
        if isinstance(
            current,
            (TimeoutError, ConnectionError, ssl.SSLError, socket.timeout, urllib.error.URLError, OSError),
        ):
            return True
        current = current.__cause__ or current.__context__
    text = str(error).lower()
    return any(marker in text for marker in NETWORK_MARKERS)


def looks_like_network(text: str) -> bool:
    lower = text.lower()
    return any(marker in lower for marker in NETWORK_MARKERS)


def retry_network(label: str, action):
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return action()
        except Exception as ex:
            if not is_transient(ex) or attempt >= MAX_ATTEMPTS:
                if is_transient(ex):
                    raise SystemExit(f"TMS {label} failed after {attempt} attempts: {ex}") from ex
                raise
            delay_ms = BACKOFF_MS[attempt - 1]
            print(
                f"TMS {label} failed (attempt {attempt}/{MAX_ATTEMPTS}): "
                f"{type(ex).__name__}: {ex}; retry in {delay_ms}ms"
            )
            time.sleep(delay_ms / 1000)
    raise SystemExit(f"TMS {label} failed after {MAX_ATTEMPTS} attempts")


def request(method: str, path: str, body: dict | None = None):
    def once():
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            f"{env('TMS_URL').rstrip('/')}{path}",
            data=data,
            method=method,
            headers={
                "Authorization": f"PrivateToken {env('TMS_PRIVATE_TOKEN')}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as ex:
            if ex.code == 404:
                return None
            detail = ex.read().decode(errors="replace")
            raise SystemExit(f"{method} {path} -> {ex.code}: {detail}") from ex

    return retry_network(f"{method} {path}", once)


def search_projects(name: str | None = None, deleted: bool = False) -> list[dict]:
    found: list[dict] = []
    skip = 0
    while True:
        payload = {"isDeleted": deleted}
        if name:
            payload["name"] = name
        page = request("POST", f"/adapters/projects/search?Skip={skip}&Take=100", payload) or []
        found.extend(page)
        if len(page) < 100:
            return found
        skip += 100


def find_project(name: str, deleted: bool = False) -> dict | None:
    for project in search_projects(name, deleted):
        if project.get("name") == name:
            return project
    return None


def archive_by_name(name: str) -> None:
    project = find_project(name)
    if project is None:
        print(f"Project not found (no-op): {name}")
        return
    request("DELETE", f"/api/v2/projects/{project['id']}")
    print(f"Archived project {project['id']}")


def ensure_project(name: str) -> dict:
    project = find_project(name)
    if project:
        print(f"Using project {name} ({project['id']})")
        return project
    archived = find_project(name, deleted=True)
    if archived:
        request("POST", f"/api/v2/projects/{archived['id']}/restore")
        print(f"Restored project {name} ({archived['id']})")
        return archived
    created = request("POST", "/adapters/projects", {"name": name})
    print(f"Created project {name} ({created['id']})")
    return created


def first_configuration_id(project_id: str) -> str:
    configs = request(
        "POST",
        "/adapters/configurations/search?Take=1",
        {"projectIds": [project_id]},
    ) or []
    if not configs:
        raise SystemExit(f"No configuration for project {project_id}")
    return configs[0]["id"]


def ensure_work_item(project_id: str) -> str:
    items = request(
        "POST",
        "/adapters/workItems/search?Take=100",
        {"filter": {"projectIds": [project_id], "isDeleted": False}},
    ) or []
    for item in items:
        if item.get("name") == WI_NAME:
            return str(item["globalId"])
    created = request(
        "POST",
        "/adapters/workItems",
        {
            "projectId": project_id,
            "name": WI_NAME,
            "entityTypeName": "TestCases",
            "duration": 1,
            "state": "Ready",
            "priority": "Medium",
        },
    )
    return str(created["globalId"])


def prepare_results(work_item_id: str) -> Path:
    dest = Path(tempfile.mkdtemp(prefix="allure-e2e-"))
    shutil.copytree(FIXTURE, dest, dirs_exist_ok=True)
    target = dest / "44444444-4444-4444-4444-444444444444-result.json"
    target.write_text(target.read_text(encoding="utf-8").replace("__WI_GLOBAL_ID__", work_item_id), encoding="utf-8")
    return dest


def run_importer(results_dir: Path, project_id: str, configuration_id: str) -> str:
    env_vars = os.environ.copy()
    env_vars.update({
        "TMS_HOST": env("TMS_URL"),
        "TMS_PRIVATE_TOKEN": env("TMS_PRIVATE_TOKEN"),
        "TMS_PROJECT_ID": project_id,
        "TMS_CONFIGURATION_ID": configuration_id,
        "TMS_CERT_VALIDATION": "false",
    })
    cmd = [
        sys.executable, "-m", "testit_importer_allure",
        "--resultsdir", str(results_dir),
        "--testrunname", "AllureE2E",
        "--linkpatterns", json.dumps(LINK_PATTERNS),
        "--certvalidation", "false",
    ]
    def once():
        proc = subprocess.run(cmd, env=env_vars, capture_output=True, text=True)
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        if proc.returncode:
            output = f"{proc.stdout}\n{proc.stderr}"
            message = f"Importer failed with code {proc.returncode}"
            if looks_like_network(output):
                raise ConnectionError(message)
            raise SystemExit(message)
        for line in (proc.stdout + proc.stderr).splitlines():
            if 'Created test run "' in line:
                return line.split('Created test run "')[1].split('"')[0]
        raise SystemExit("Importer did not print created test run id")

    return retry_network("importer", once)


def autotest_by_external_id(project_id: str, external_id: str) -> dict:
    found = request(
        "POST",
        "/adapters/autoTests/search?Take=10",
        {
            "filter": {"projectIds": [project_id], "externalIds": [external_id], "isDeleted": False},
            "includes": {"includeSteps": True, "includeLinks": True, "includeLabels": True},
        },
    ) or []
    if not found:
        raise SystemExit(f"Autotest not found: {external_id}")
    return found[0]


def outcome_matches(actual: str, expected: str) -> bool:
    aliases = {
        "passed": {"passed", "succeeded"},
        "failed": {"failed"},
        "skipped": {"skipped", "incomplete"},
    }
    return actual.lower() in aliases.get(expected.lower(), {expected.lower()})


def result_outcome(item: dict) -> str:
    status = item.get("status")
    if isinstance(status, dict):
        return str(status.get("type") or status.get("code") or "")
    return str(item.get("outcome") or status or "")


def collect_results(test_run_id: str) -> dict:
    results = request(
        "POST",
        "/adapters/testResults/search?Take=100",
        {"testRunIds": [test_run_id]},
    ) or []
    by_ext = {}
    for item in results:
        ext = item.get("autotestExternalId") or item.get("autoTestExternalId")
        if ext:
            by_ext[ext] = item
    missing = [ext for ext in EXPECTED if ext not in by_ext]
    if missing:
        raise SystemExit(f"Missing test results: {missing}; got {sorted(by_ext)}")
    return by_ext


def assert_autotests(project_id: str, by_ext: dict) -> None:
    for ext, expected in EXPECTED.items():
        auto = autotest_by_external_id(project_id, ext)
        if auto.get("name") != expected["name"]:
            raise SystemExit(f"{ext}: name {auto.get('name')!r} != {expected['name']!r}")
        outcome = result_outcome(by_ext[ext])
        if not outcome_matches(outcome, expected["outcome"]):
            raise SystemExit(f"{ext}: outcome {outcome!r} != {expected['outcome']!r}")


def assert_passed_steps(project_id: str) -> None:
    steps = autotest_by_external_id(project_id, "e2e-passed").get("steps") or []
    if not steps or steps[0].get("title") != "Open page" or not (steps[0].get("steps") or []):
        raise SystemExit(f"e2e-passed steps mismatch: {steps}")


def assert_links_and_work_item(project_id: str, work_item_id: str) -> None:
    linked = autotest_by_external_id(project_id, "e2e-links")
    urls = {link.get("url") for link in (linked.get("links") or [])}
    expected_urls = {
        "https://jira.example/browse/BUG-88",
        "https://tms.example/workItems/TESTIT-201",
    }
    if not expected_urls <= urls:
        raise SystemExit(f"e2e-links urls mismatch: {sorted(urls)}")
    work_items = request("GET", f"/adapters/autoTests/{linked['id']}/work-items") or []
    global_ids = {str(item.get("globalId") or item.get("id")) for item in work_items}
    if work_item_id not in global_ids:
        raise SystemExit(f"e2e-links is not linked to WI {work_item_id}: {work_items}")


def validate(project_id: str, test_run_id: str, work_item_id: str) -> None:
    if not request("GET", f"/adapters/testRuns/{test_run_id}"):
        raise SystemExit(f"Test run not found: {test_run_id}")
    assert_autotests(project_id, collect_results(test_run_id))
    assert_passed_steps(project_id)
    assert_links_and_work_item(project_id, work_item_id)
    print(f"Validated test run {test_run_id} in project {project_id}")


def main(argv: list[str]) -> None:
    if len(argv) < 2:
        raise SystemExit("usage: e2e.py prepare|run|validate|cleanup-name")
    cmd = argv[1]
    project_name = env("TMS_CI_PROJECT_NAME")
    if cmd == "prepare":
        archive_by_name(project_name)
        return
    if cmd == "cleanup-name":
        archive_by_name(project_name)
        return
    if cmd != "run":
        raise SystemExit(f"unknown command: {cmd}")

    project = ensure_project(project_name)
    configuration_id = first_configuration_id(project["id"])
    work_item_id = ensure_work_item(project["id"])
    results_dir = prepare_results(work_item_id)
    try:
        test_run_id = run_importer(results_dir, project["id"], configuration_id)
        validate(project["id"], test_run_id, work_item_id)
    finally:
        shutil.rmtree(results_dir, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv)
