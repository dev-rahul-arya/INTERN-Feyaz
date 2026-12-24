import time

import httpx

BASE = "/repos/octo/app/actions"


def test_list_workflows(auth_client, fake):
    fake.on("GET", f"{BASE}/workflows", json={"total_count": 1, "workflows": [
        {"id": 7, "name": "CI", "path": ".github/workflows/ci.yml", "state": "active"}]})
    d = auth_client.get(f"{BASE}/workflows").json()["data"]
    assert d["total_count"] == 1 and d["items"][0]["name"] == "CI"


def test_dispatch_uses_default_branch(auth_client, fake):
    fake.on("GET", "/repos/octo/app", json={"default_branch": "main"})
    fake.on("POST", f"{BASE}/workflows/ci.yml/dispatches", status=204)
    r = auth_client.post(f"{BASE}/dispatch", json={"workflow_id": "ci.yml", "inputs": {"env": "staging"}})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["dispatched"] and d["ref"] == "main" and d["workflow_run_id"] is None
    assert fake.body("POST", f"{BASE}/workflows/ci.yml/dispatches") == {"ref": "main", "inputs": {"env": "staging"}}


def test_dispatch_without_trigger_surfaces_422(auth_client, fake):
    fake.on("POST", f"{BASE}/workflows/7/dispatches", status=422,
            json={"message": "Workflow does not have 'workflow_dispatch' trigger"})
    r = auth_client.post(f"{BASE}/dispatch", json={"workflow_id": 7, "ref": "main"})
    assert r.status_code == 422 and "workflow_dispatch" in r.json()["error"]["message"]


def test_list_runs_for_workflow_with_filters(auth_client, fake):
    fake.on("GET", f"{BASE}/workflows/ci.yml/runs", json={"total_count": 1, "workflow_runs": [
        {"id": 55, "name": "CI", "status": "completed", "conclusion": "failure", "actor": {"login": "octo"}}]})
    r = auth_client.post(f"{BASE}/runs/query", json={"workflow_id": "ci.yml", "status": "failure", "branch": "main"})
    d = r.json()["data"]
    assert d["items"][0]["conclusion"] == "failure" and d["items"][0]["actor"] == "octo"
    params = fake.requests("GET", f"{BASE}/workflows/ci.yml/runs")[-1].url.params
    assert params["status"] == "failure" and params["branch"] == "main" and "actor" not in params


def test_run_controls(auth_client, fake):
    fake.on("POST", f"{BASE}/runs/55/rerun-failed-jobs", status=201)
    fake.on("POST", f"{BASE}/runs/55/cancel", status=202)
    fake.on("POST", f"{BASE}/runs/55/rerun", status=201)

    r = auth_client.post(f"{BASE}/runs/55", json={"action": "rerun_failed", "enable_debug_logging": True})
    assert r.json()["data"]["action"] == "rerun_failed"
    assert fake.body("POST", f"{BASE}/runs/55/rerun-failed-jobs") == {"enable_debug_logging": True}

    assert auth_client.post(f"{BASE}/runs/55/cancel").json()["data"]["message"] == "Cancellation requested"
    assert auth_client.post(f"{BASE}/runs/55/rerun", json={}).status_code == 200
    assert auth_client.post(f"{BASE}/runs/55", json={"action": "explode"}).status_code == 422


def test_cancel_completed_run_conflict(auth_client, fake):
    fake.on("POST", f"{BASE}/runs/56/cancel", status=409,
            json={"message": "Cannot cancel a workflow run that is completed."})
    r = auth_client.post(f"{BASE}/runs/56/cancel")
    assert r.status_code == 409 and r.json()["status"] == "error"


def test_jobs_with_steps(auth_client, fake):
    fake.on("GET", f"{BASE}/runs/55/jobs", json={"total_count": 1, "jobs": [
        {"id": 900, "name": "build", "status": "completed", "conclusion": "success",
         "steps": [{"number": 1, "name": "Checkout", "status": "completed", "conclusion": "success"}]}]})
    d = auth_client.get(f"{BASE}/runs/55/jobs").json()["data"]
    assert d["items"][0]["steps"][0]["name"] == "Checkout"


def test_run_logs_zip_download_without_leaking_token(auth_client, fake):
    fake.on("GET", f"{BASE}/runs/55/logs", status=302,
            headers={"location": "https://blob.example.net/logs/55.zip?sig=abc"})
    fake.on("GET", "blob.example.net/logs/55.zip", content=b"PK\x03\x04zipdata")
    r = auth_client.get(f"{BASE}/runs/55/logs")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.content == b"PK\x03\x04zipdata" and "attachment" in r.headers["content-disposition"]
    blob_request = fake.requests("GET", "blob.example.net/logs/55.zip")[0]
    assert "authorization" not in blob_request.headers

    d = auth_client.get(f"{BASE}/runs/55/logs/url").json()["data"]
    assert d["download_url"].startswith("https://blob.example.net/")


def test_job_logs_tail(auth_client, fake):
    fake.on("GET", f"{BASE}/jobs/900/logs", status=302, headers={"location": "https://blob.example.net/j/900"})
    fake.on("GET", "blob.example.net/j/900", content=b"line1\nline2\nline3\n")
    d = auth_client.get(f"{BASE}/jobs/900/logs", params={"tail": 2}).json()["data"]
    assert d == {"job_id": 900, "total_lines": 3, "returned_lines": 2, "truncated": True, "log": "line2\nline3"}


def test_rate_limit_exhausted_short_circuits(auth_client, fake):
    reset = str(int(time.time()) + 600)
    fake.on("GET", f"{BASE}/workflows", json={"total_count": 0, "workflows": []},
            headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset})
    first = auth_client.get(f"{BASE}/workflows")
    assert first.status_code == 200 and first.json()["rate_limit"]["remaining"] == 0
    calls = len(fake.calls)
    second = auth_client.get(f"{BASE}/runs")
    assert second.status_code == 429 and int(second.headers["retry-after"]) > 0
    assert len(fake.calls) == calls  # GitHub was not called again


def test_github_rate_limit_403_maps_to_429(auth_client, fake):
    fake.on("GET", f"{BASE}/runs", handler=lambda req: httpx.Response(
        403, json={"message": "API rate limit exceeded"},
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 60)}))
    r = auth_client.get(f"{BASE}/runs")
    assert r.status_code == 429 and "rate limit" in r.json()["error"]["message"]


def test_missing_scope_403_is_explained(auth_client, fake):
    fake.on("POST", f"{BASE}/runs/55/cancel", status=403, json={"message": "Resource not accessible"},
            headers={"x-accepted-oauth-scopes": "repo, workflow", "x-oauth-scopes": "repo"})
    r = auth_client.post(f"{BASE}/runs/55/cancel")
    assert r.status_code == 403 and "requires scope: repo, workflow" in r.json()["error"]["message"]


def test_github_5xx_maps_to_502(auth_client, fake):
    fake.on("GET", f"{BASE}/runs/1", status=503, json={"message": "Service Unavailable"})
    assert auth_client.get(f"{BASE}/runs/1").status_code == 502
