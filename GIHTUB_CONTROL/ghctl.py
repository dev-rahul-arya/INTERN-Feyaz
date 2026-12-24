#!/usr/bin/env python3
"""
ghctl - control GitHub from the command line using the GitHub REST API.

Uses only the Python standard library. Authenticate with a Personal Access
Token in the GITHUB_TOKEN (or GH_TOKEN) environment variable, or in a `.env`
file next to this script:  GITHUB_TOKEN=ghp_xxx

Run `python3 ghctl.py --help` or `python3 ghctl.py <command> --help`.
The GitHub class can also be imported and used as a small library.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API_URL = "https://api.github.com"
API_VERSION = "2022-11-28"
TOKEN_KEYS = ("GITHUB_TOKEN", "GH_TOKEN")


# --------------------------------------------------------------------------- #
# API client
# --------------------------------------------------------------------------- #
class GitHubError(Exception):
    def __init__(self, status: int, message: str, errors=None):
        self.status = status
        self.errors = errors
        super().__init__(message)

    def __str__(self) -> str:
        text = f"HTTP {self.status}: {self.args[0]}" if self.status else self.args[0]
        if self.errors:
            text += "\n  " + "\n  ".join(
                e.get("message") or json.dumps(e) if isinstance(e, dict) else str(e)
                for e in self.errors
            )
        return text


def load_token() -> str | None:
    for key in TOKEN_KEYS:
        if os.environ.get(key):
            return os.environ[key].strip()
    for env_file in (Path.cwd() / ".env", Path(__file__).resolve().parent / ".env"):
        if not env_file.is_file():
            continue
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip().removeprefix("export ").strip() in TOKEN_KEYS:
                return value.strip().strip("'\"")
    return None


class GitHub:
    """Minimal GitHub REST API client."""

    def __init__(self, token: str | None = None, base_url: str = API_URL, timeout: int = 30):
        self.token = token
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._login: str | None = None

    # -- low level ---------------------------------------------------------- #
    def _url(self, path: str, params: dict | None = None) -> str:
        url = path if path.startswith("http") else f"{self.base_url}/{path.lstrip('/')}"
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode(clean, doseq=True)
        return url

    def raw_request(self, method: str, path: str, params=None, body=None,
                    accept: str = "application/vnd.github+json"):
        """Perform a request; returns (status, headers, bytes)."""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self._url(path, params), data=data, method=method.upper())
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", API_VERSION)
        req.add_header("User-Agent", "ghctl")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            try:
                payload = json.loads(text)
            except ValueError:
                payload = {"message": text or e.reason}
            message = payload.get("message", str(e.reason)) if isinstance(payload, dict) else text
            if e.code in (403, 429) and e.headers.get("X-RateLimit-Remaining") == "0":
                reset = int(e.headers.get("X-RateLimit-Reset", "0"))
                message += f" (rate limit exhausted, resets at {time.strftime('%H:%M:%S', time.localtime(reset))})"
            if e.code == 401:
                message += " - check your GITHUB_TOKEN"
            errors = payload.get("errors") if isinstance(payload, dict) else None
            raise GitHubError(e.code, message, errors) from None
        except urllib.error.URLError as e:
            raise GitHubError(0, f"Network error: {e.reason}") from None

    def request(self, method: str, path: str, params=None, body=None):
        _, _, content = self.raw_request(method, path, params, body)
        return json.loads(content) if content else None

    def get(self, path, **params):
        return self.request("GET", path, params=params)

    def post(self, path, body=None):
        return self.request("POST", path, body=body)

    def patch(self, path, body=None):
        return self.request("PATCH", path, body=body)

    def put(self, path, body=None):
        return self.request("PUT", path, body=body)

    def delete(self, path, body=None):
        return self.request("DELETE", path, body=body)

    def paginate(self, path: str, params: dict | None = None, limit: int | None = 30,
                 items_key: str | None = None) -> list:
        """Follow `Link: rel="next"` headers until `limit` items are collected."""
        params = dict(params or {})
        params.setdefault("per_page", 100 if limit is None else max(1, min(100, limit)))
        url, results = self._url(path, params), []
        while url:
            _, headers, content = self.raw_request("GET", url)
            page = json.loads(content) if content else []
            if items_key:
                page = page.get(items_key, [])
            results.extend(page)
            if limit is not None and len(results) >= limit:
                return results[:limit]
            match = re.search(r'<([^>]+)>;\s*rel="next"', headers.get("Link", ""))
            url = match.group(1) if match else None
        return results

    # -- helpers ------------------------------------------------------------ #
    def login(self) -> str:
        if self._login is None:
            if not self.token:
                raise GitHubError(0, "No token set: cannot determine your username. "
                                     "Set GITHUB_TOKEN or pass a full OWNER/REPO.")
            self._login = self.get("/user")["login"]
        return self._login

    def repo_path(self, spec: str) -> str:
        """'owner/repo' -> 'repos/owner/repo'; bare 'repo' uses the authenticated user."""
        spec = spec.strip().removesuffix(".git")
        spec = re.sub(r"^(https?://)?(www\.)?github\.com/", "", spec).strip("/")
        if "/" not in spec:
            spec = f"{self.login()}/{spec}"
        owner, repo = spec.split("/")[:2]
        return f"/repos/{owner}/{repo}"


# --------------------------------------------------------------------------- #
# Output helpers
# --------------------------------------------------------------------------- #
def short_date(value: str | None) -> str:
    return (value or "")[:10]


def print_table(rows: list, columns: list[tuple[str, callable]], max_width: int = 60):
    if not rows:
        print("(no results)")
        return
    cells = [[str(fn(r) if fn(r) is not None else "") for _, fn in columns] for r in rows]
    cells = [[c.replace("\n", " ")[:max_width] for c in row] for row in cells]
    headers = [h for h, _ in columns]
    widths = [max(len(h), *(len(row[i]) for row in cells)) for i, h in enumerate(headers)]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers).rstrip())
    print(fmt.format(*("-" * w for w in widths)).rstrip())
    for row in cells:
        print(fmt.format(*row).rstrip())


def print_kv(pairs: list[tuple[str, object]]):
    width = max(len(k) for k, _ in pairs)
    for key, value in pairs:
        print(f"{key:<{width}}  {'' if value is None else value}")


def emit(args, data, human):
    """Print JSON when --json is passed, otherwise the human-readable view."""
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2))
    else:
        human(data)


def confirm(prompt: str, expected: str) -> bool:
    try:
        return input(f"{prompt}\nType '{expected}' to confirm: ").strip() == expected
    except EOFError:
        return False


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #
REPO_COLS = [
    ("NAME", lambda r: r["full_name"]),
    ("VIS", lambda r: "private" if r["private"] else "public"),
    ("STARS", lambda r: r["stargazers_count"]),
    ("LANG", lambda r: r.get("language")),
    ("UPDATED", lambda r: short_date(r.get("pushed_at") or r.get("updated_at"))),
    ("DESCRIPTION", lambda r: r.get("description")),
]
ISSUE_COLS = [
    ("#", lambda i: i["number"]),
    ("STATE", lambda i: i["state"]),
    ("TITLE", lambda i: i["title"]),
    ("AUTHOR", lambda i: i["user"]["login"]),
    ("LABELS", lambda i: ",".join(l["name"] for l in i.get("labels", []))),
    ("UPDATED", lambda i: short_date(i["updated_at"])),
]


def cmd_whoami(gh: GitHub, args):
    user = gh.get("/user")
    emit(args, user, lambda u: print_kv([
        ("Login", u["login"]), ("Name", u.get("name")), ("Email", u.get("email")),
        ("Public repos", u.get("public_repos")), ("Private repos", u.get("total_private_repos")),
        ("Followers", u.get("followers")), ("Profile", u["html_url"]),
    ]))


def cmd_rate(gh: GitHub, args):
    data = gh.get("/rate_limit")
    def human(d):
        rows = [dict(name=k, **v) for k, v in d["resources"].items()]
        print_table(rows, [
            ("RESOURCE", lambda r: r["name"]), ("USED", lambda r: r["used"]),
            ("REMAINING", lambda r: r["remaining"]), ("LIMIT", lambda r: r["limit"]),
            ("RESETS", lambda r: time.strftime("%H:%M:%S", time.localtime(r["reset"]))),
        ])
    emit(args, data, human)


# -- repos ------------------------------------------------------------------ #
def cmd_repo_list(gh: GitHub, args):
    params = {"sort": args.sort}
    if args.org:
        path = f"/orgs/{args.org}/repos"
        params["type"] = args.type
    elif args.user:
        path = f"/users/{args.user}/repos"
    else:
        path = "/user/repos"
        params["affiliation"] = "owner,collaborator,organization_member"
        if args.type != "all":
            params["visibility"] = args.type if args.type in ("public", "private") else None
    repos = gh.paginate(path, params, args.limit)
    emit(args, repos, lambda d: print_table(d, REPO_COLS))


def cmd_repo_view(gh: GitHub, args):
    r = gh.get(gh.repo_path(args.repo))
    emit(args, r, lambda r: print_kv([
        ("Name", r["full_name"]), ("Description", r.get("description")),
        ("Visibility", r.get("visibility")), ("Default branch", r["default_branch"]),
        ("Language", r.get("language")), ("Stars", r["stargazers_count"]),
        ("Forks", r["forks_count"]), ("Open issues", r["open_issues_count"]),
        ("Created", short_date(r["created_at"])), ("Last push", short_date(r["pushed_at"])),
        ("URL", r["html_url"]), ("Clone", r["clone_url"]),
    ]))


def cmd_repo_create(gh: GitHub, args):
    body = {"name": args.name, "description": args.description, "private": args.private,
            "auto_init": args.init, "homepage": args.homepage}
    if args.gitignore:
        body["gitignore_template"] = args.gitignore
    if args.license:
        body["license_template"] = args.license
    body = {k: v for k, v in body.items() if v is not None}
    path = f"/orgs/{args.org}/repos" if args.org else "/user/repos"
    r = gh.post(path, body)
    emit(args, r, lambda r: print(f"Created {r['full_name']}\n{r['html_url']}"))


def cmd_repo_edit(gh: GitHub, args):
    body = {"description": args.description, "homepage": args.homepage,
            "default_branch": args.default_branch, "name": args.rename}
    if args.visibility:
        body["private"] = args.visibility == "private"
    if args.archive is not None:
        body["archived"] = args.archive
    body = {k: v for k, v in body.items() if v is not None}
    if not body:
        sys.exit("Nothing to change. See `repo edit --help`.")
    r = gh.patch(gh.repo_path(args.repo), body)
    emit(args, r, lambda r: print(f"Updated {r['full_name']}"))


def cmd_repo_delete(gh: GitHub, args):
    path = gh.repo_path(args.repo)
    full = path.removeprefix("/repos/")
    if not args.yes and not confirm(f"This permanently deletes {full}.", full):
        sys.exit("Aborted.")
    gh.delete(path)
    print(f"Deleted {full}")


def cmd_repo_fork(gh: GitHub, args):
    body = {"organization": args.org} if args.org else {}
    r = gh.post(f"{gh.repo_path(args.repo)}/forks", body)
    emit(args, r, lambda r: print(f"Forked to {r['full_name']}\n{r['html_url']}"))


def cmd_star(gh: GitHub, args):
    full = gh.repo_path(args.repo).removeprefix("/repos/")
    if args.remove:
        gh.delete(f"/user/starred/{full}")
        print(f"Unstarred {full}")
    else:
        gh.put(f"/user/starred/{full}")
        print(f"Starred {full}")


# -- issues ----------------------------------------------------------------- #
def cmd_issue_list(gh: GitHub, args):
    params = {"state": args.state, "labels": args.label, "assignee": args.assignee}
    items = gh.paginate(f"{gh.repo_path(args.repo)}/issues", params, None if args.limit == 0 else args.limit * 2)
    issues = [i for i in items if "pull_request" not in i][: args.limit or None]  # API mixes in PRs
    emit(args, issues, lambda d: print_table(d, ISSUE_COLS))


def cmd_issue_view(gh: GitHub, args):
    base = gh.repo_path(args.repo)
    issue = gh.get(f"{base}/issues/{args.number}")
    comments = gh.paginate(f"{base}/issues/{args.number}/comments", limit=args.comments) if args.comments else []
    def human(i):
        print_kv([("Title", f"#{i['number']} {i['title']}"), ("State", i["state"]),
                  ("Author", i["user"]["login"]),
                  ("Labels", ", ".join(l["name"] for l in i.get("labels", []))),
                  ("Assignees", ", ".join(a["login"] for a in i.get("assignees", []))),
                  ("Created", short_date(i["created_at"])), ("URL", i["html_url"])])
        print("\n" + (i.get("body") or "(no description)"))
        for c in comments:
            print(f"\n--- {c['user']['login']} on {short_date(c['created_at'])} ---\n{c['body']}")
    emit(args, {**issue, "comments_list": comments} if comments else issue, human)


def cmd_issue_create(gh: GitHub, args):
    body = {"title": args.title, "body": args.body}
    if args.label:
        body["labels"] = args.label
    if args.assignee:
        body["assignees"] = args.assignee
    i = gh.post(f"{gh.repo_path(args.repo)}/issues", body)
    emit(args, i, lambda i: print(f"Created issue #{i['number']}\n{i['html_url']}"))


def cmd_issue_state(gh: GitHub, args):
    state = "closed" if args.cmd == "close" else "open"
    body = {"state": state}
    if state == "closed" and args.reason:
        body["state_reason"] = args.reason
    i = gh.patch(f"{gh.repo_path(args.repo)}/issues/{args.number}", body)
    emit(args, i, lambda i: print(f"Issue #{i['number']} is now {i['state']}"))


def cmd_issue_comment(gh: GitHub, args):
    c = gh.post(f"{gh.repo_path(args.repo)}/issues/{args.number}/comments", {"body": args.body})
    emit(args, c, lambda c: print(f"Comment added\n{c['html_url']}"))


# -- pull requests ---------------------------------------------------------- #
def cmd_pr_list(gh: GitHub, args):
    prs = gh.paginate(f"{gh.repo_path(args.repo)}/pulls", {"state": args.state, "base": args.base}, args.limit)
    emit(args, prs, lambda d: print_table(d, [
        ("#", lambda p: p["number"]), ("STATE", lambda p: "draft" if p.get("draft") else p["state"]),
        ("TITLE", lambda p: p["title"]), ("AUTHOR", lambda p: p["user"]["login"]),
        ("BRANCH", lambda p: f"{p['head']['ref']} -> {p['base']['ref']}"),
        ("UPDATED", lambda p: short_date(p["updated_at"])),
    ]))


def cmd_pr_view(gh: GitHub, args):
    p = gh.get(f"{gh.repo_path(args.repo)}/pulls/{args.number}")
    def human(p):
        state = "merged" if p.get("merged") else ("draft" if p.get("draft") else p["state"])
        print_kv([("Title", f"#{p['number']} {p['title']}"), ("State", state),
                  ("Author", p["user"]["login"]),
                  ("Branch", f"{p['head']['label']} -> {p['base']['ref']}"),
                  ("Mergeable", p.get("mergeable_state")),
                  ("Changes", f"+{p['additions']} -{p['deletions']} in {p['changed_files']} files, {p['commits']} commits"),
                  ("URL", p["html_url"])])
        print("\n" + (p.get("body") or "(no description)"))
    emit(args, p, human)


def cmd_pr_create(gh: GitHub, args):
    path = gh.repo_path(args.repo)
    base = args.base or gh.get(path)["default_branch"]
    body = {"title": args.title, "head": args.head, "base": base, "body": args.body, "draft": args.draft}
    p = gh.post(f"{path}/pulls", body)
    emit(args, p, lambda p: print(f"Created PR #{p['number']}\n{p['html_url']}"))


def cmd_pr_merge(gh: GitHub, args):
    body = {"merge_method": args.method}
    if args.title:
        body["commit_title"] = args.title
    r = gh.put(f"{gh.repo_path(args.repo)}/pulls/{args.number}/merge", body)
    emit(args, r, lambda r: print(f"{r['message']} ({r['sha'][:7]})"))


def cmd_pr_close(gh: GitHub, args):
    p = gh.patch(f"{gh.repo_path(args.repo)}/pulls/{args.number}", {"state": "closed"})
    emit(args, p, lambda p: print(f"PR #{p['number']} closed"))


# -- branches --------------------------------------------------------------- #
def cmd_branch_list(gh: GitHub, args):
    branches = gh.paginate(f"{gh.repo_path(args.repo)}/branches", limit=args.limit)
    emit(args, branches, lambda d: print_table(d, [
        ("BRANCH", lambda b: b["name"]), ("SHA", lambda b: b["commit"]["sha"][:7]),
        ("PROTECTED", lambda b: "yes" if b.get("protected") else ""),
    ]))


def cmd_branch_create(gh: GitHub, args):
    path = gh.repo_path(args.repo)
    source = args.source or gh.get(path)["default_branch"]
    sha = gh.get(f"{path}/git/ref/heads/{urllib.parse.quote(source)}")["object"]["sha"]
    ref = gh.post(f"{path}/git/refs", {"ref": f"refs/heads/{args.name}", "sha": sha})
    emit(args, ref, lambda r: print(f"Created branch {args.name} from {source} ({sha[:7]})"))


def cmd_branch_delete(gh: GitHub, args):
    gh.delete(f"{gh.repo_path(args.repo)}/git/refs/heads/{urllib.parse.quote(args.name)}")
    print(f"Deleted branch {args.name}")


def cmd_commits(gh: GitHub, args):
    params = {"sha": args.branch, "path": args.path, "author": args.author}
    commits = gh.paginate(f"{gh.repo_path(args.repo)}/commits", params, args.limit)
    emit(args, commits, lambda d: print_table(d, [
        ("SHA", lambda c: c["sha"][:7]),
        ("DATE", lambda c: short_date(c["commit"]["author"]["date"])),
        ("AUTHOR", lambda c: (c.get("author") or {}).get("login") or c["commit"]["author"]["name"]),
        ("MESSAGE", lambda c: c["commit"]["message"].splitlines()[0]),
    ], max_width=72))


# -- files (contents API) --------------------------------------------------- #
def _contents_path(gh: GitHub, repo: str, file_path: str) -> str:
    return f"{gh.repo_path(repo)}/contents/{urllib.parse.quote(file_path.strip('/'))}"


def cmd_file_get(gh: GitHub, args):
    path = _contents_path(gh, args.repo, args.path)
    meta = gh.get(path, ref=args.ref)
    if isinstance(meta, list):  # directory
        emit(args, meta, lambda d: print_table(
            sorted(d, key=lambda e: (e["type"] != "dir", e["name"])),
            [("TYPE", lambda e: e["type"]), ("SIZE", lambda e: e["size"] if e["type"] == "file" else ""),
             ("NAME", lambda e: e["name"] + ("/" if e["type"] == "dir" else ""))]))
        return
    if args.json:
        print(json.dumps(meta, indent=2))
        return
    # raw media type works for files of any size (base64 `content` is empty above 1 MB)
    _, _, content = gh.raw_request("GET", gh._url(path, {"ref": args.ref}), accept="application/vnd.github.raw")
    if args.output:
        Path(args.output).write_bytes(content)
        print(f"Saved {meta['path']} ({len(content)} bytes) to {args.output}")
    else:
        sys.stdout.buffer.write(content)


def cmd_file_put(gh: GitHub, args):
    if args.file:
        content = Path(args.file).read_bytes()
    elif args.content is not None:
        content = args.content.encode()
    else:
        content = sys.stdin.buffer.read()
    path = _contents_path(gh, args.repo, args.path)
    sha = None
    try:
        existing = gh.get(path, ref=args.branch)
        if isinstance(existing, dict):
            sha = existing["sha"]
    except GitHubError as e:
        if e.status != 404:
            raise
    body = {"message": args.message or f"{'Update' if sha else 'Add'} {args.path}",
            "content": base64.b64encode(content).decode(), "branch": args.branch, "sha": sha}
    r = gh.put(path, {k: v for k, v in body.items() if v is not None})
    emit(args, r, lambda r: print(f"{'Updated' if sha else 'Created'} {r['content']['path']} "
                                  f"in commit {r['commit']['sha'][:7]}\n{r['content']['html_url']}"))


def cmd_file_delete(gh: GitHub, args):
    path = _contents_path(gh, args.repo, args.path)
    sha = gh.get(path, ref=args.branch)["sha"]
    body = {"message": args.message or f"Delete {args.path}", "sha": sha, "branch": args.branch}
    r = gh.delete(path, {k: v for k, v in body.items() if v is not None})
    emit(args, r, lambda r: print(f"Deleted {args.path} in commit {r['commit']['sha'][:7]}"))


# -- releases --------------------------------------------------------------- #
def cmd_release_list(gh: GitHub, args):
    rels = gh.paginate(f"{gh.repo_path(args.repo)}/releases", limit=args.limit)
    emit(args, rels, lambda d: print_table(d, [
        ("TAG", lambda r: r["tag_name"]), ("NAME", lambda r: r.get("name")),
        ("TYPE", lambda r: "draft" if r["draft"] else ("pre-release" if r["prerelease"] else "release")),
        ("PUBLISHED", lambda r: short_date(r.get("published_at"))),
    ]))


def cmd_release_create(gh: GitHub, args):
    body = {"tag_name": args.tag, "name": args.name or args.tag, "body": args.notes,
            "draft": args.draft, "prerelease": args.prerelease,
            "target_commitish": args.target, "generate_release_notes": args.generate_notes}
    r = gh.post(f"{gh.repo_path(args.repo)}/releases", {k: v for k, v in body.items() if v is not None})
    emit(args, r, lambda r: print(f"Created release {r['tag_name']}\n{r['html_url']}"))


# -- search / gists / raw api ----------------------------------------------- #
def cmd_search(gh: GitHub, args):
    kind = args.kind
    items = gh.paginate(f"/search/{kind}", {"q": args.query, "sort": args.sort}, args.limit, items_key="items")
    if kind == "repositories":
        human = lambda d: print_table(d, REPO_COLS)
    elif kind == "issues":
        human = lambda d: print_table(d, [
            ("REPO", lambda i: i["repository_url"].split("/repos/")[1]),
            ("#", lambda i: i["number"]), ("TYPE", lambda i: "pr" if "pull_request" in i else "issue"),
            ("STATE", lambda i: i["state"]), ("TITLE", lambda i: i["title"])])
    elif kind == "users":
        human = lambda d: print_table(d, [("LOGIN", lambda u: u["login"]), ("TYPE", lambda u: u["type"]),
                                          ("URL", lambda u: u["html_url"])])
    else:  # code
        human = lambda d: print_table(d, [("REPO", lambda c: c["repository"]["full_name"]),
                                          ("PATH", lambda c: c["path"])], max_width=90)
    emit(args, items, human)


def cmd_gist_create(gh: GitHub, args):
    files = {Path(f).name: {"content": Path(f).read_text()} for f in args.files}
    g = gh.post("/gists", {"description": args.description, "public": args.public, "files": files})
    emit(args, g, lambda g: print(f"Created gist\n{g['html_url']}"))


def cmd_gist_list(gh: GitHub, args):
    gists = gh.paginate("/gists", limit=args.limit)
    emit(args, gists, lambda d: print_table(d, [
        ("ID", lambda g: g["id"]), ("PUBLIC", lambda g: "yes" if g["public"] else "no"),
        ("FILES", lambda g: ", ".join(g["files"])), ("DESCRIPTION", lambda g: g.get("description")),
    ]))


def _coerce(value: str):
    """Turn -f values into JSON types where it is unambiguous (true/false/null/numbers)."""
    try:
        return json.loads(value) if value in ("true", "false", "null") or re.fullmatch(r"-?\d+(\.\d+)?", value) else value
    except ValueError:
        return value


def cmd_api(gh: GitHub, args):
    method = args.method.upper()
    fields = {}
    for item in args.field or []:
        if "=" not in item:
            sys.exit(f"Invalid field '{item}', expected key=value")
        k, v = item.split("=", 1)
        fields[k] = _coerce(v)
    body = json.loads(Path(args.input).read_text()) if args.input else None
    if method == "GET":
        if args.paginate:
            data = gh.paginate(args.path, fields, limit=None)
        else:
            data = gh.request("GET", args.path, params=fields)
    else:
        data = gh.request(method, args.path, body=body if body is not None else (fields or None))
    if data is not None:
        print(json.dumps(data, indent=2))


# --------------------------------------------------------------------------- #
# CLI definition
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print raw JSON from the API")

    p = argparse.ArgumentParser(
        prog="ghctl",
        description="Control GitHub via the REST API. REPO can be OWNER/NAME, a github.com URL, "
                    "or just NAME (uses your account).",
    )
    sub = p.add_subparsers(dest="group", required=True, metavar="COMMAND")

    def leaf(parent, name, fn, help_text, **kw):
        sp = parent.add_parser(name, help=help_text, parents=[common], **kw)
        sp.set_defaults(func=fn, cmd=name)
        return sp

    def limit(sp, default=30):
        sp.add_argument("-L", "--limit", type=int, default=default, help=f"max results (default {default})")

    leaf(sub, "whoami", cmd_whoami, "show the authenticated user")
    leaf(sub, "rate", cmd_rate, "show API rate-limit status")

    # repo
    repo = sub.add_parser("repo", help="repositories").add_subparsers(dest="cmd", required=True, metavar="ACTION")
    sp = leaf(repo, "list", cmd_repo_list, "list repositories")
    sp.add_argument("--user", help="list another user's public repos")
    sp.add_argument("--org", help="list an organization's repos")
    sp.add_argument("--type", default="all", choices=["all", "public", "private", "forks", "sources", "member"])
    sp.add_argument("--sort", default="pushed", choices=["created", "updated", "pushed", "full_name"])
    limit(sp)
    sp = leaf(repo, "view", cmd_repo_view, "show repository details")
    sp.add_argument("repo")
    sp = leaf(repo, "create", cmd_repo_create, "create a repository")
    sp.add_argument("name")
    sp.add_argument("-d", "--description")
    sp.add_argument("--private", action="store_true")
    sp.add_argument("--org", help="create inside this organization")
    sp.add_argument("--homepage")
    sp.add_argument("--init", action="store_true", help="create an initial commit with a README")
    sp.add_argument("--gitignore", help="gitignore template, e.g. Python, Node")
    sp.add_argument("--license", help="license template, e.g. mit, apache-2.0")
    sp = leaf(repo, "edit", cmd_repo_edit, "change repository settings")
    sp.add_argument("repo")
    sp.add_argument("-d", "--description")
    sp.add_argument("--homepage")
    sp.add_argument("--visibility", choices=["public", "private"])
    sp.add_argument("--default-branch")
    sp.add_argument("--rename", help="new repository name")
    sp.add_argument("--archive", action=argparse.BooleanOptionalAction, default=None)
    sp = leaf(repo, "delete", cmd_repo_delete, "delete a repository (needs delete_repo scope)")
    sp.add_argument("repo")
    sp.add_argument("-y", "--yes", action="store_true", help="skip confirmation")
    sp = leaf(repo, "fork", cmd_repo_fork, "fork a repository")
    sp.add_argument("repo")
    sp.add_argument("--org", help="fork into this organization")

    sp = leaf(sub, "star", cmd_star, "star (or --remove to unstar) a repository")
    sp.add_argument("repo")
    sp.add_argument("--remove", action="store_true")

    # issue
    issue = sub.add_parser("issue", help="issues").add_subparsers(dest="cmd", required=True, metavar="ACTION")
    sp = leaf(issue, "list", cmd_issue_list, "list issues")
    sp.add_argument("repo")
    sp.add_argument("-s", "--state", default="open", choices=["open", "closed", "all"])
    sp.add_argument("-l", "--label", help="comma-separated labels")
    sp.add_argument("-a", "--assignee")
    limit(sp)
    sp = leaf(issue, "view", cmd_issue_view, "show an issue")
    sp.add_argument("repo")
    sp.add_argument("number", type=int)
    sp.add_argument("-c", "--comments", type=int, default=0, metavar="N", help="also show N comments")
    sp = leaf(issue, "create", cmd_issue_create, "open an issue")
    sp.add_argument("repo")
    sp.add_argument("-t", "--title", required=True)
    sp.add_argument("-b", "--body", default="")
    sp.add_argument("-l", "--label", action="append", help="repeatable")
    sp.add_argument("-a", "--assignee", action="append", help="repeatable")
    for name in ("close", "reopen"):
        sp = leaf(issue, name, cmd_issue_state, f"{name} an issue")
        sp.add_argument("repo")
        sp.add_argument("number", type=int)
        if name == "close":
            sp.add_argument("--reason", choices=["completed", "not_planned"])
    sp = leaf(issue, "comment", cmd_issue_comment, "comment on an issue or PR")
    sp.add_argument("repo")
    sp.add_argument("number", type=int)
    sp.add_argument("-b", "--body", required=True)

    # pr
    pr = sub.add_parser("pr", help="pull requests").add_subparsers(dest="cmd", required=True, metavar="ACTION")
    sp = leaf(pr, "list", cmd_pr_list, "list pull requests")
    sp.add_argument("repo")
    sp.add_argument("-s", "--state", default="open", choices=["open", "closed", "all"])
    sp.add_argument("--base")
    limit(sp)
    sp = leaf(pr, "view", cmd_pr_view, "show a pull request")
    sp.add_argument("repo")
    sp.add_argument("number", type=int)
    sp = leaf(pr, "create", cmd_pr_create, "open a pull request")
    sp.add_argument("repo")
    sp.add_argument("-t", "--title", required=True)
    sp.add_argument("-H", "--head", required=True, help="source branch (or user:branch for forks)")
    sp.add_argument("-B", "--base", help="target branch (default: repo default branch)")
    sp.add_argument("-b", "--body", default="")
    sp.add_argument("--draft", action="store_true")
    sp = leaf(pr, "merge", cmd_pr_merge, "merge a pull request")
    sp.add_argument("repo")
    sp.add_argument("number", type=int)
    sp.add_argument("-m", "--method", default="merge", choices=["merge", "squash", "rebase"])
    sp.add_argument("--title", help="merge commit title")
    sp = leaf(pr, "close", cmd_pr_close, "close a pull request without merging")
    sp.add_argument("repo")
    sp.add_argument("number", type=int)

    # branch
    br = sub.add_parser("branch", help="branches").add_subparsers(dest="cmd", required=True, metavar="ACTION")
    sp = leaf(br, "list", cmd_branch_list, "list branches")
    sp.add_argument("repo")
    limit(sp, 100)
    sp = leaf(br, "create", cmd_branch_create, "create a branch")
    sp.add_argument("repo")
    sp.add_argument("name")
    sp.add_argument("--from", dest="source", help="source branch (default: repo default branch)")
    sp = leaf(br, "delete", cmd_branch_delete, "delete a branch")
    sp.add_argument("repo")
    sp.add_argument("name")

    sp = leaf(sub, "commits", cmd_commits, "list recent commits")
    sp.add_argument("repo")
    sp.add_argument("-b", "--branch")
    sp.add_argument("--path", help="only commits touching this path")
    sp.add_argument("--author")
    limit(sp, 20)

    # file
    fl = sub.add_parser("file", help="read/write files in a repo").add_subparsers(dest="cmd", required=True, metavar="ACTION")
    sp = leaf(fl, "get", cmd_file_get, "print a file, or list a directory")
    sp.add_argument("repo")
    sp.add_argument("path", nargs="?", default="")
    sp.add_argument("-r", "--ref", help="branch, tag or commit")
    sp.add_argument("-o", "--output", help="save to this local file")
    sp = leaf(fl, "put", cmd_file_put, "create or update a file (commits directly)")
    sp.add_argument("repo")
    sp.add_argument("path", help="path inside the repo")
    src = sp.add_mutually_exclusive_group()
    src.add_argument("-f", "--file", help="local file to upload (default: stdin)")
    src.add_argument("-c", "--content", help="literal content")
    sp.add_argument("-m", "--message", help="commit message")
    sp.add_argument("-b", "--branch")
    sp = leaf(fl, "delete", cmd_file_delete, "delete a file (commits directly)")
    sp.add_argument("repo")
    sp.add_argument("path")
    sp.add_argument("-m", "--message")
    sp.add_argument("-b", "--branch")

    # release
    rl = sub.add_parser("release", help="releases").add_subparsers(dest="cmd", required=True, metavar="ACTION")
    sp = leaf(rl, "list", cmd_release_list, "list releases")
    sp.add_argument("repo")
    limit(sp)
    sp = leaf(rl, "create", cmd_release_create, "create a release")
    sp.add_argument("repo")
    sp.add_argument("tag")
    sp.add_argument("-n", "--name")
    sp.add_argument("--notes")
    sp.add_argument("--target", help="branch or commit to tag (default: default branch)")
    sp.add_argument("--draft", action="store_true")
    sp.add_argument("--prerelease", action="store_true")
    sp.add_argument("--generate-notes", action="store_true", help="auto-generate release notes")

    # gist
    gs = sub.add_parser("gist", help="gists").add_subparsers(dest="cmd", required=True, metavar="ACTION")
    sp = leaf(gs, "list", cmd_gist_list, "list your gists")
    limit(sp)
    sp = leaf(gs, "create", cmd_gist_create, "create a gist from local files")
    sp.add_argument("files", nargs="+")
    sp.add_argument("-d", "--description", default="")
    sp.add_argument("--public", action="store_true")

    sp = leaf(sub, "search", cmd_search, "search GitHub")
    sp.add_argument("kind", choices=["repositories", "issues", "users", "code"])
    sp.add_argument("query", help="e.g. 'language:python stars:>1000'")
    sp.add_argument("--sort")
    limit(sp, 20)

    sp = leaf(sub, "api", cmd_api, "call any REST endpoint directly")
    sp.add_argument("method", help="GET, POST, PATCH, PUT, DELETE")
    sp.add_argument("path", help="e.g. /repos/OWNER/REPO/labels")
    sp.add_argument("-f", "--field", action="append", metavar="KEY=VALUE",
                    help="query param (GET) or JSON body field (others); repeatable")
    sp.add_argument("--input", metavar="FILE", help="JSON file to send as the request body")
    sp.add_argument("--paginate", action="store_true", help="fetch all pages (GET only)")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    gh = GitHub(load_token())
    try:
        args.func(gh, args)
    except GitHubError as e:
        print(f"error: {e}", file=sys.stderr)
        if not gh.token and e.status in (401, 403, 404):
            print("hint: no token configured - set GITHUB_TOKEN (see README.md)", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
