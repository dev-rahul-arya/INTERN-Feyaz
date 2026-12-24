import base64

GRAPHQL = {"data": {"user": {
    "status": {"emoji": ":rocket:", "message": "Shipping", "indicatesLimitedAvailability": False, "expiresAt": None},
    "pinnedItems": {"nodes": [{"nameWithOwner": "octo/app", "description": "d", "url": "https://github.com/octo/app",
                               "stargazerCount": 5, "forkCount": 1, "primaryLanguage": {"name": "Python"}}]},
    "contributionsCollection": {
        "totalCommitContributions": 40, "totalIssueContributions": 3, "totalPullRequestContributions": 6,
        "totalPullRequestReviewContributions": 2, "totalRepositoryContributions": 1, "restrictedContributionsCount": 9,
        "contributionCalendar": {"totalContributions": 60,
                                 "weeks": [{"contributionDays": [{"date": "2026-12-01", "contributionCount": 4,
                                                                  "color": "#40c463"}]}]}}}}}


def setup_profile(fake):
    fake.on("GET", "/user/orgs", json=[{"id": 9, "login": "dseu", "description": "Uni"}])
    fake.on("GET", "/users/octo/events", json=[
        {"id": "1", "type": "PushEvent", "repo": {"name": "octo/app"}, "created_at": "2026-12-20T10:00:00Z",
         "payload": {"ref": "refs/heads/main", "size": 2}},
        {"id": "2", "type": "PullRequestEvent", "repo": {"name": "octo/app"},
         "payload": {"action": "opened", "pull_request": {"number": 4, "title": "Add API"}}},
    ])
    fake.on("POST", "/graphql", json=GRAPHQL)


def test_get_profile_combines_rest_and_graphql(auth_client, fake):
    setup_profile(fake)
    r = auth_client.get("/profile", params={"include_calendar": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["endpoint"] == "GET /profile" and body["rate_limit"]["remaining"] == 4999
    d = body["data"]
    assert d["user"]["login"] == "octo" and d["user"]["total_private_repos"] == 2
    assert d["organizations"][0]["login"] == "dseu"
    assert [e["summary"] for e in d["recent_activity"]] == ["Pushed 2 commit(s) to main",
                                                            "Opened pull request #4: Add API"]
    assert d["recent_activity"][0]["repo"] == "octo/app"
    assert d["status"]["message"] == "Shipping"
    assert d["pinned_repositories"][0]["language"] == "Python"
    assert d["contributions"]["commits"] == 40 and d["contributions"]["calendar"][0]["count"] == 4
    assert d["graphql_error"] is None


def test_profile_query_json_body_and_soft_graphql_failure(auth_client, fake):
    setup_profile(fake)
    fake.on("POST", "/graphql", json={"errors": [{"message": "Your token has not been granted the required scopes"}]})
    r = auth_client.post("/profile/query", json={"include_events": False, "include_orgs": False})
    assert r.status_code == 200
    d = r.json()["data"]
    assert d["recent_activity"] is None and d["organizations"] is None
    assert "required scopes" in d["graphql_error"]


def test_profile_query_rejects_unknown_fields(auth_client):
    r = auth_client.post("/profile/query", json={"include_evnts": False})
    assert r.status_code == 422


def test_update_profile_sends_only_given_fields(auth_client, fake):
    fake.on("PATCH", "/user", json={**fake.routes[("GET", "/user")]["json"], "bio": "New bio"})
    r = auth_client.patch("/profile", json={"bio": "New bio", "location": "Delhi"})
    assert r.status_code == 200 and r.json()["data"]["bio"] == "New bio"
    assert fake.body("PATCH", "/user") == {"bio": "New bio", "location": "Delhi"}
    assert auth_client.patch("/profile", json={}).status_code == 422


def test_readme_get_when_repo_missing(auth_client):
    d = auth_client.get("/profile/readme").json()["data"]
    assert d["repo_exists"] is False and d["readme_exists"] is False and d["repository"] == "octo/octo"


def test_readme_get_existing(auth_client, fake):
    fake.on("GET", "/repos/octo/octo", json={"private": False})
    fake.on("GET", "/repos/octo/octo/contents/README.md", json={
        "type": "file", "path": "README.md", "name": "README.md", "sha": "s1", "size": 7,
        "encoding": "base64", "content": base64.b64encode(b"# Hello").decode()})
    d = auth_client.get("/profile/readme").json()["data"]
    assert d["content"] == "# Hello" and d["visible_on_profile"] is True and d["sha"] == "s1"


def test_readme_put_creates_profile_repo(auth_client, fake):
    fake.on("POST", "/user/repos", status=201, json={"name": "octo", "private": False})
    fake.on("PUT", "/repos/octo/octo/contents/README.md", status=201,
            json={"content": {"path": "README.md", "sha": "n1", "html_url": "https://x"}, "commit": {"sha": "c1"}})
    r = auth_client.put("/profile/readme", json={"content": "# Hi there"})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["repo_created"] and d["readme_created"] and d["commit_sha"] == "c1"
    assert fake.body("POST", "/user/repos")["private"] is False
    put = fake.body("PUT", "/repos/octo/octo/contents/README.md")
    assert base64.b64decode(put["content"]) == b"# Hi there" and "sha" not in put


def test_readme_put_updates_existing_with_sha(auth_client, fake):
    fake.on("GET", "/repos/octo/octo", json={"private": True})
    fake.on("GET", "/repos/octo/octo/contents/README.md", json={"type": "file", "sha": "old"})
    fake.on("PUT", "/repos/octo/octo/contents/README.md",
            json={"content": {"path": "README.md", "sha": "n2"}, "commit": {"sha": "c2"}})
    d = auth_client.put("/profile/readme", json={"content": "x", "create_repo_if_missing": False}).json()["data"]
    assert d["repo_created"] is False and d["readme_created"] is False
    assert d["visible_on_profile"] is False and "private" in d["note"]
    assert fake.body("PUT", "/repos/octo/octo/contents/README.md")["sha"] == "old"


def test_readme_put_without_permission_to_create(auth_client):
    r = auth_client.put("/profile/readme", json={"content": "x", "create_repo_if_missing": False})
    assert r.status_code == 404
