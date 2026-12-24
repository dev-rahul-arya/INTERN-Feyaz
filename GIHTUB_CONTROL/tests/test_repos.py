import base64

import httpx


def repo(name="app", **kw):
    return {"id": hash(name) % 10000, "name": name, "full_name": f"octo/{name}", "owner": {"login": "octo"},
            "private": False, "html_url": f"https://github.com/octo/{name}", "default_branch": "main", **kw}


def test_list_repos_paginates(auth_client, fake):
    def handler(request: httpx.Request):
        page = request.url.params.get("page")
        if page == "1":
            return httpx.Response(200, json=[repo("a"), repo("b")], headers={
                **fake.rate, "link": '<https://api.github.com/user/repos?page=2&per_page=2>; rel="next"'})
        return httpx.Response(200, json=[repo("c")], headers=fake.rate)

    fake.on("GET", "/user/repos", handler=handler)
    d = auth_client.get("/repos", params={"per_page": 2}).json()["data"]
    assert [r["name"] for r in d["items"]] == ["a", "b"] and d["next_page"] == 2
    q = fake.requests("GET", "/user/repos")[-1].url.params
    assert q["affiliation"] == "owner,collaborator,organization_member" and q["visibility"] == "all"

    d = auth_client.post("/repos/query", json={"per_page": 2, "fetch_all": True}).json()["data"]
    assert [r["name"] for r in d["items"]] == ["a", "b", "c"] and d["next_page"] is None and d["count"] == 3


def test_update_repo_maps_visibility(auth_client, fake):
    fake.on("PATCH", "/repos/octo/app", json=repo("renamed", private=True))
    r = auth_client.patch("/repos/octo/app", json={"name": "renamed", "visibility": "private",
                                                    "description": "New"})
    assert r.status_code == 200 and r.json()["data"]["name"] == "renamed"
    assert fake.body("PATCH", "/repos/octo/app") == {"name": "renamed", "private": True, "description": "New"}
    assert auth_client.patch("/repos/octo/app", json={}).status_code == 422
    assert auth_client.patch("/repos/octo/app", json={"visibility": "secret"}).status_code == 422


def test_topics_are_normalized_and_validated(auth_client, fake):
    fake.on("PUT", "/repos/octo/app/topics", json={"names": ["fastapi", "git-hub"]})
    r = auth_client.put("/repos/octo/app/topics", json={"names": ["FastAPI", "Git Hub", "fastapi"]})
    assert r.json()["data"]["names"] == ["fastapi", "git-hub"]
    assert fake.body("PUT", "/repos/octo/app/topics") == {"names": ["fastapi", "git-hub"]}
    assert auth_client.put("/repos/octo/app/topics", json={"names": ["bad_topic!"]}).status_code == 422


def test_contents_directory_and_files(auth_client, fake):
    fake.on("GET", "/repos/octo/app/contents", json=[
        {"name": "z.py", "path": "z.py", "type": "file", "size": 3, "sha": "1"},
        {"name": "src", "path": "src", "type": "dir", "size": 0, "sha": "2"}])
    d = auth_client.get("/repos/octo/app/contents").json()["data"]
    assert d["type"] == "dir" and [e["name"] for e in d["entries"]] == ["src", "z.py"]

    fake.on("GET", "/repos/octo/app/contents/docs/a.md", json={
        "type": "file", "path": "docs/a.md", "name": "a.md", "sha": "s", "size": 5, "encoding": "base64",
        "content": base64.b64encode("héllo".encode()).decode()})
    d = auth_client.post("/repos/octo/app/contents/query", json={"path": "docs/a.md", "ref": "dev"}).json()["data"]
    assert d["content"] == "héllo" and d["encoding"] == "utf-8"
    assert fake.requests("GET", "/repos/octo/app/contents/docs/a.md")[-1].url.params["ref"] == "dev"

    fake.on("GET", "/repos/octo/app/contents/logo.png", json={
        "type": "file", "path": "logo.png", "sha": "p", "encoding": "base64",
        "content": base64.b64encode(b"\x89PNG\xff").decode()})
    d = auth_client.get("/repos/octo/app/contents", params={"path": "logo.png"}).json()["data"]
    assert d["encoding"] == "base64" and base64.b64decode(d["content"]) == b"\x89PNG\xff"


def test_put_contents_create_then_update(auth_client, fake):
    commit = {"content": {"path": "notes.md", "sha": "new"}, "commit": {"sha": "c1", "html_url": "u"}}
    fake.on("PUT", "/repos/octo/app/contents/notes.md", status=201, json=commit)
    d = auth_client.put("/repos/octo/app/contents", json={"path": "notes.md", "content": "hi"}).json()["data"]
    assert d["action"] == "created" and d["commit_sha"] == "c1"
    body = fake.body("PUT", "/repos/octo/app/contents/notes.md")
    assert body["message"] == "Add notes.md" and "sha" not in body and base64.b64decode(body["content"]) == b"hi"

    fake.on("GET", "/repos/octo/app/contents/notes.md", json={"type": "file", "sha": "old"})
    d = auth_client.put("/repos/octo/app/contents",
                        json={"path": "notes.md", "content": "aGk=", "encoding": "base64", "branch": "dev"}).json()["data"]
    assert d["action"] == "updated"
    body = fake.body("PUT", "/repos/octo/app/contents/notes.md")
    assert body["sha"] == "old" and body["branch"] == "dev" and body["message"] == "Update notes.md"

    bad = auth_client.put("/repos/octo/app/contents", json={"path": "x", "content": "@@", "encoding": "base64"})
    assert bad.status_code == 422


def test_delete_contents(auth_client, fake):
    fake.on("GET", "/repos/octo/app/contents/old.txt", json={"type": "file", "sha": "s9"})
    fake.on("DELETE", "/repos/octo/app/contents/old.txt", json={"commit": {"sha": "c9"}})
    r = auth_client.request("DELETE", "/repos/octo/app/contents", json={"path": "old.txt"})
    assert r.json()["data"]["action"] == "deleted"
    assert fake.body("DELETE", "/repos/octo/app/contents/old.txt") == {"message": "Delete old.txt", "sha": "s9"}
    missing = auth_client.request("DELETE", "/repos/octo/app/contents", json={"path": "nope.txt"})
    assert missing.status_code == 404


def test_create_branch_from_default(auth_client, fake):
    fake.on("GET", "/repos/octo/app", json=repo())
    fake.on("GET", "/repos/octo/app/git/ref/heads/main", json={"object": {"sha": "abc123"}})
    fake.on("POST", "/repos/octo/app/git/refs", status=201, json={"ref": "refs/heads/feat"})
    r = auth_client.post("/repos/octo/app/branches", json={"name": "feat"})
    assert r.status_code == 201 and r.json()["data"] == {"name": "feat", "sha": "abc123", "from_branch": "main"}


def test_issues_list_excludes_pull_requests(auth_client, fake):
    fake.on("GET", "/repos/octo/app/issues", json=[
        {"number": 1, "title": "Bug", "state": "open", "html_url": "u", "user": {"login": "a"}},
        {"number": 2, "title": "PR", "state": "open", "html_url": "u", "pull_request": {}}])
    d = auth_client.get("/repos/octo/app/issues").json()["data"]
    assert [i["number"] for i in d["items"]] == [1] and d["items"][0]["user"] == "a"


def test_invalid_owner_is_rejected(auth_client):
    assert auth_client.get("/repos/-bad-/app").status_code == 422
