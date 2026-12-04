"""GitLab and Gitea/Forgejo support, against small fake forges served locally."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from mygits import forge, prcache
from mygits import git as g

from conftest import commit, git

TOKEN = "s3cret"


class Fake:
    """The state of a fake forge, and the requests it saw."""

    def __init__(self, kind, sandbox, host):
        self.kind, self.sandbox, self.host = kind, sandbox, host
        self.prs: list[dict] = []
        self.forked = False
        self.seen: list[tuple[str, str, dict]] = []
        self.clock = 0

    def stamp(self):
        self.clock += 1
        return f"2026-12-04T10:00:{self.clock:02d}Z"

    def sha(self, owner, branch):
        return g.rev(f"refs/heads/{branch}", self.sandbox / owner / "proj.git") or ""

    # --- Gitea ------------------------------------------------------------
    def gitea_pr(self, p):
        return {"number": p["n"], "html_url": f"https://{self.host}/alice/proj/pulls/{p['n']}",
                "state": "closed" if p["state"] != "open" else "open",
                "merged": p["state"] == "merged", "title": p["title"],
                "updated_at": p["updated"], "user": {"login": "me"},
                "head": {"ref": p["branch"], "sha": self.sha(p["owner"], p["branch"]),
                         "repo": {"full_name": f"{p['owner']}/proj"}},
                "base": {"ref": "main", "repo": {"full_name": "alice/proj"}}}

    def gitea(self, method, path, q, body):
        if path == "/api/v1/version":
            return 200, {"version": "9.0.0+forgejo"}
        if path == "/api/v1/user":
            return 200, {"login": "me"}
        if path == "/api/v1/repos/issues/search":
            since = q.get("since", [""])[0]
            hits = [p for p in self.prs if p["updated"] >= since]
            if int(q.get("page", ["1"])[0]) > 1:
                hits = []
            return 200, [{"number": p["n"], "repository": {"full_name": "alice/proj"},
                          "pull_request": {}} for p in hits]
        m = re.fullmatch(r"/api/v1/repos/alice/proj/pulls/(\d+)", path)
        if m:
            return 200, self.gitea_pr(self.prs[int(m.group(1)) - 1])
        if path == "/api/v1/repos/alice/proj/pulls" and method == "GET":
            return 200, [self.gitea_pr(p) for p in self.prs] if q.get("page") == ["1"] else []
        if path == "/api/v1/repos/alice/proj/pulls" and method == "POST":
            owner, branch = body["head"].split(":") if ":" in body["head"] else ("alice", body["head"])
            p = dict(n=len(self.prs) + 1, owner=owner, branch=branch, title=body["title"],
                     state="open", updated=self.stamp())
            self.prs.append(p)
            return 201, self.gitea_pr(p)
        if path == "/api/v1/repos/alice/proj/forks" and method == "POST":
            self.forked = True
            return 202, {"full_name": "me/proj", "clone_url": f"https://{self.host}/me/proj.git",
                         "ssh_url": f"git@{self.host}:me/proj.git"}
        return 404, {"message": "not found"}

    # --- GitLab -----------------------------------------------------------
    PROJ = {1: "alice/proj", 2: "me/proj"}

    def gitlab_mr(self, p):
        return {"iid": p["n"], "web_url": f"https://{self.host}/alice/proj/-/merge_requests/{p['n']}",
                "state": {"open": "opened"}.get(p["state"], p["state"]), "title": p["title"],
                "updated_at": p["updated"], "author": {"username": "me"}, "draft": False,
                "source_branch": p["branch"], "target_branch": "main",
                "source_project_id": 2 if p["owner"] == "me" else 1, "target_project_id": 1,
                "sha": self.sha(p["owner"], p["branch"])}

    def project(self, pid):
        path = self.PROJ[pid]
        return {"id": pid, "path_with_namespace": path,
                "http_url_to_repo": f"https://{self.host}/{path}.git",
                "ssh_url_to_repo": f"git@{self.host}:{path}.git"}

    def gitlab(self, method, path, q, body):
        if path == "/api/v4/version":
            return 401, {"message": "401 Unauthorized"}
        if path == "/api/v4/user":
            return 200, {"username": "me"}
        if path == "/api/v4/merge_requests":
            since = q.get("updated_after", [""])[0]
            if int(q.get("page", ["1"])[0]) > 1:
                return 200, []
            return 200, [self.gitlab_mr(p) for p in self.prs if p["updated"] >= since]
        ids = {"alice%2Fproj": 1, "me%2Fproj": 2, "1": 1, "2": 2}
        m = re.fullmatch(r"/api/v4/projects/([^/]+)(/.*)?", path)
        if not m or m.group(1) not in ids or (ids[m.group(1)] == 2 and not self.forked):
            return 404, {"message": "404 Project Not Found"}
        pid, rest = ids[m.group(1)], m.group(2) or ""
        if rest == "" and method == "GET":
            return 200, self.project(pid)
        if rest == "/fork" and method == "POST":
            self.forked = True
            return 201, self.project(2)
        mm = re.fullmatch(r"/merge_requests/(\d+)", rest)
        if mm:
            return 200, self.gitlab_mr(self.prs[int(mm.group(1)) - 1])
        if rest == "/merge_requests" and method == "GET":
            br = q.get("source_branch", [None])[0]
            return 200, [self.gitlab_mr(p) for p in self.prs if p["branch"] == br]
        if rest == "/merge_requests" and method == "POST":
            assert body["target_project_id"] == 1
            p = dict(n=len(self.prs) + 1, owner=self.PROJ[pid].split("/")[0],
                     branch=body["source_branch"], title=body["title"], state="open",
                     updated=self.stamp())
            self.prs.append(p)
            return 201, self.gitlab_mr(p)
        return 404, {"message": "not found"}


@pytest.fixture
def fake_forge(request, sandbox, monkeypatch):
    kind = request.param
    host = {"gitea": "forge.test", "gitlab": "lab.test"}[kind]
    fake = Fake(kind, sandbox, host)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def handle_one(self, method):
            sp = urlsplit(self.path)
            q = parse_qs(sp.query)
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n)) if n else None
            fake.seen.append((method, sp.path, q))
            auth = self.headers.get("Authorization", "") + self.headers.get("PRIVATE-TOKEN", "")
            if TOKEN not in auth and not sp.path.endswith("/version"):
                status, out = 401, {"message": "401 Unauthorized"}
            else:
                status, out = getattr(fake, kind)(method, sp.path, q, body)
            data = json.dumps(out).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.handle_one("GET")

        def do_POST(self):
            self.handle_one("POST")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fake.api = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("FAKE_TOKEN", TOKEN)
    proj = sandbox / "work" / "proj"
    git("config", f"url.{sandbox}/.insteadOf", f"https://{host}/", cwd=proj)
    git("remote", "set-url", "origin", f"https://{host}/alice/proj.git", cwd=proj)
    git("remote", "remove", "fork", cwd=proj)
    cfg = sandbox / "mygits.toml"
    cfg.write_text(f'[forge.hosts."{host}"]\ntype = "{kind}"\nurl = "{fake.api}"\n'
                   f'token_env = "FAKE_TOKEN"\n' + cfg.read_text())
    yield fake
    srv.shutdown()


def states(mg, *args):
    rows = json.loads(mg("status", "--json", "-l", *args).output)
    return {(r["name"], b["name"]): (b["state"], b["pr"]) for r in rows for b in r["branches"]}


@pytest.mark.parametrize("fake_forge", ["gitea", "gitlab"], indirect=True)
def test_propose_and_track_on_rest_forges(mg, sandbox, fake_forge):
    fake, proj = fake_forge, sandbox / "work" / "proj"
    noun = "MR" if fake.kind == "gitlab" else "PR"
    git("switch", "-q", "-c", "feat", cwd=proj)
    commit(proj, "a.txt", "1\n", "Make it better")
    assert f"push to (new fork), open {noun} to alice/proj main" in \
        mg("propose", "-n", "proj").output
    out = mg("propose", "-y", "proj").output
    assert "opened https://" in out and fake.forked
    url = fake.prs and (f"https://{fake.host}/alice/proj/-/merge_requests/1" if fake.kind == "gitlab"
                        else f"https://{fake.host}/alice/proj/pulls/1")
    assert fake.prs[0]["branch"] == "feat" and fake.prs[0]["title"] == "Make it better"
    assert git("config", "remote.fork.url", cwd=proj) == f"https://{fake.host}/me/proj.git"
    assert states(mg)[("proj", "feat")] == ("proposed", url)
    # The cache knows it, and the listing finds the local branch.
    listed = mg("prs", "list").output
    assert f"{fake.host}/alice/proj#1" in listed and "proj feat" in listed
    assert "recorded but not cached" not in mg("prs", "check").output
    # A push made outside mygits: the cache notices without the network.
    commit(proj, "a.txt", "2\n")
    git("push", "-q", "fork", "feat", cwd=proj)
    git("fetch", "-q", "fork", cwd=proj)
    assert "head moved since seen" in mg("status").output
    # Merged on the forge: an incremental sync sees it.
    fake.prs[0].update(state="merged", updated=fake.stamp())
    n_before = len(fake.seen)
    mg("status", "--prs")
    lists = [q for m, p, q in fake.seen[n_before:]
             if p.endswith(("/merge_requests", "/issues/search"))]
    assert lists and all(q.get("updated_after" if fake.kind == "gitlab" else "since")
                         for q in lists)
    assert states(mg)[("proj", "feat")][0] == "merged"
    # A full sync and clearing work too.
    assert "(full sync)" in mg("prs", "sync", "--full", fake.host).output
    mg("prs", "clear", fake.host)
    assert prcache.cached_hosts() == []
    assert states(mg)[("proj", "feat")][0] == "merged"        # git config still records it


@pytest.mark.parametrize("fake_forge", ["gitea", "gitlab"], indirect=True)
def test_sync_without_token_warns(mg, sandbox, fake_forge, monkeypatch):
    monkeypatch.delenv("FAKE_TOKEN")
    monkeypatch.delenv("GITLAB_TOKEN", raising=False)
    monkeypatch.delenv("GITEA_TOKEN", raising=False)
    monkeypatch.delenv("FORGEJO_TOKEN", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(sandbox / "noconfig"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")      # no glab
    res = mg("prs", "sync", fake_forge.host, ok=False)
    assert res.exit_code == 1 and "no token for" in res.output and "FAKE_TOKEN" in res.output


@pytest.mark.parametrize("fake_forge", ["gitea", "gitlab"], indirect=True)
def test_probe_finds_the_kind(sandbox, fake_forge):
    class Cfg:
        forge = {"hosts": {"new.test": {"url": fake_forge.api}}}
    assert forge.needs_probe("new.test", Cfg)
    assert forge.probe("new.test", Cfg) == fake_forge.kind
    assert forge.kind_of("new.test", Cfg) == fake_forge.kind and not forge.needs_probe("new.test", Cfg)


def test_reused_branch_name_is_not_the_old_proposal(sandbox):
    """A merged proposal found by branch name does not claim new work on that name."""
    from mygits.model import Branch, Repo
    proj = sandbox / "work" / "proj"
    old = commit(proj, "x.txt", "1\n")
    new = commit(proj, "x.txt", "2\n")
    p = forge.Proposal("h", 1, "u", "alice/proj", "main", "me/proj", "b", old, state="MERGED")
    r = Repo("proj", proj / ".git", proj)
    assert prcache._fits(r, Branch("b", old), p)
    assert not prcache._fits(r, Branch("b", new), p)
    p.state = "OPEN"
    assert prcache._fits(r, Branch("b", new), p)
