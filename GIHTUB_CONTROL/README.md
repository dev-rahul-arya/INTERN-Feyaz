# ghctl — GitHub from the terminal via the REST API

A single-file Python CLI (standard library only, Python 3.9+) for managing
repositories, issues, pull requests, branches, files, releases and gists
through the [GitHub REST API](https://docs.github.com/en/rest).

## Setup

1. Create a token at <https://github.com/settings/tokens>
   - **Fine-grained token** (recommended): pick the repos and grant the
     permissions you need (Contents, Issues, Pull requests, Administration
     for create/delete).
   - **Classic token**: scopes `repo`, `gist`, and `delete_repo` if you want
     to delete repos.
2. Give the token to ghctl, either:
   ```bash
   cp .env.example .env      # then paste the token into .env
   # or
   export GITHUB_TOKEN=ghp_xxx
   ```
3. Check it works:
   ```bash
   python3 ghctl.py whoami
   ```

Optional alias: `alias ghctl="python3 $PWD/ghctl.py"`

Public data (viewing public repos, issues, files) works without a token, but
is limited to 60 requests/hour. With a token you get 5,000/hour.

## Usage

`REPO` can be `owner/name`, a `https://github.com/owner/name` URL, or just
`name` (meaning one of your own repos). Add `--json` to any command for the
raw API response.

```bash
# Repositories
ghctl repo list                          # your repos
ghctl repo list --user torvalds -L 5
ghctl repo view octocat/Hello-World
ghctl repo create my-project --private --init -d "Test repo" --gitignore Python --license mit
ghctl repo edit my-project --description "New text" --visibility public
ghctl repo fork octocat/Spoon-Knife
ghctl repo delete my-project              # asks you to type the name first
ghctl star octocat/Hello-World            # --remove to unstar

# Issues
ghctl issue list my-project -s all
ghctl issue create my-project -t "Bug: crash on start" -b "Steps..." -l bug
ghctl issue view my-project 1 -c 10       # with 10 comments
ghctl issue comment my-project 1 -b "Fixed in main"
ghctl issue close my-project 1 --reason completed

# Branches, files and commits
ghctl branch create my-project feature-x
ghctl file put my-project docs/notes.md -f ./notes.md -m "Add notes" -b feature-x
echo "hello" | ghctl file put my-project hello.txt
ghctl file get my-project                 # list the repo root
ghctl file get my-project README.md -o README.local.md
ghctl commits my-project -b feature-x

# Pull requests
ghctl pr create my-project -t "Add notes" -H feature-x
ghctl pr list my-project
ghctl pr view my-project 2
ghctl pr merge my-project 2 -m squash
ghctl branch delete my-project feature-x

# Releases, gists, search
ghctl release create my-project v1.0.0 --generate-notes
ghctl gist create script.py --public -d "handy script"
ghctl search repositories "language:python stars:>5000" -L 10
ghctl rate                                # remaining API quota

# Anything else: call any endpoint directly
ghctl api GET /repos/octocat/Hello-World/languages
ghctl api POST /repos/me/my-project/labels -f name=urgent -f color=ff0000
ghctl api GET /user/followers --paginate
```

Run `ghctl <command> --help` (e.g. `ghctl pr create --help`) for every option.

## Using it as a library

```python
from ghctl import GitHub, load_token

gh = GitHub(load_token())
print(gh.get("/user")["login"])
for repo in gh.paginate("/user/repos", limit=200):
    print(repo["full_name"])
gh.post("/repos/me/my-project/issues", {"title": "From Python"})
```

## Notes

- Keep `.env` out of git (already in `.gitignore`). Never commit your token.
- `repo delete`, `file put` and `file delete` change things on GitHub
  immediately; `file put/delete` make a commit directly on the branch.
