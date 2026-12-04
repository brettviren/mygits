# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""Talking to code forges about proposals (pull or merge requests).

Three kinds are supported:

- ``github`` :: through the ``gh`` CLI (its login and hosts).
- ``gitlab`` :: the REST API v4 (gitlab.com or self-hosted); merge requests.
- ``gitea``  :: the REST API v1 of Gitea and Forgejo (eg codeberg.org).

A host's kind is known (github.com, gitlab.com, codeberg.org), set in the
config, or found once by asking the host (``probe``) and remembered::

    [forge.hosts]
    "gitlab.cern.ch" = "gitlab"
    "git.example.org" = { type = "gitea", url = "https://git.example.org",
                          token_env = "EXAMPLE_TOKEN" }

Tokens are read from the environment (``token_env``, else ``GITLAB_TOKEN``
or ``GITEA_TOKEN``/``FORGEJO_TOKEN``) or from the forge's own CLI config
(``glab``, ``tea``); mygits never stores them.  Upstreams on no known forge
get the fallback: ``git format-patch`` files to send by hand.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from . import http
from .http import HttpError

KINDS = ("github", "gitlab", "gitea")
KNOWN = {"github.com": "github", "gitlab.com": "gitlab", "codeberg.org": "gitea"}
PROBE_AGAIN = datetime.timedelta(days=7)      # re-ask a host that is no forge


class ForgeError(RuntimeError):
    pass


def now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(s: str | None) -> datetime.datetime | None:
    if not s:
        return None
    try:
        t = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


@dataclass
class Proposal:
    """A pull request (GitHub, Gitea, Forgejo) or merge request (GitLab)."""
    host: str
    number: int
    url: str
    base: str                  # project path it targets, eg "owner/name"
    base_branch: str
    head: str                  # project path holding the branch ("" if deleted)
    head_branch: str
    head_sha: str = ""
    state: str = "OPEN"        # OPEN, CLOSED or MERGED
    draft: bool = False
    merge_sha: str | None = None
    updated: str = ""          # when the forge last changed it
    title: str = ""
    author: str = ""
    fetched: str = ""          # when mygits last saw it

    @property
    def key(self) -> str:
        return f"{self.base.lower()}#{self.number}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Proposal":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def noun(kind: str | None) -> str:
    return "MR" if kind == "gitlab" else "PR"


# --- hosts ------------------------------------------------------------------

def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or "~/.cache"
    return Path(base).expanduser() / "mygits" / "forges"


def _registry_path() -> Path:
    return cache_dir() / "hosts.json"


def registry() -> dict:
    """What mygits learned about hosts: {host: {kind, checked, login}}."""
    try:
        return json.loads(_registry_path().read_text())
    except (OSError, ValueError):
        return {}


def remember(host: str, **kw) -> None:
    reg = registry()
    reg.setdefault(host, {}).update(kw)
    p = _registry_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(reg, indent=1, sort_keys=True))
        tmp.replace(p)
    except OSError:
        pass


def host_conf(host: str, cfg) -> dict:
    """The config's [forge.hosts] entry for *host*, as a table."""
    hosts = (cfg.forge.get("hosts") or {}) if cfg is not None else {}
    v = hosts.get(host) or hosts.get(host.lower())
    if isinstance(v, str):
        return {"type": v}
    return dict(v or {})


def kind_of(host: str, cfg=None) -> str | None:
    """The forge kind of *host* from the config, the well-known hosts, or an
    earlier probe; None if unknown or not a forge.  Never asks the network."""
    if not host:
        return None
    t = host_conf(host, cfg).get("type")
    if t:
        return t if t in KINDS else None
    if host.lower() in KNOWN:
        return KNOWN[host.lower()]
    k = registry().get(host, {}).get("kind")
    return k if k in KINDS else None


def needs_probe(host: str, cfg=None) -> bool:
    if not host or "." not in host or kind_of(host, cfg):
        return False
    if host_conf(host, cfg).get("type"):
        return False
    seen = parse_time(registry().get(host, {}).get("checked"))
    return seen is None or datetime.datetime.now(datetime.timezone.utc) - seen > PROBE_AGAIN


def probe(host: str, cfg=None) -> str | None:
    """Ask *host* which forge it runs (Gitea/Forgejo or GitLab), and remember."""
    base = host_conf(host, cfg).get("url") or f"https://{host}"
    kind = None
    try:
        _, v = http.request("GET", f"{base}/api/v1/version", timeout=5)
        if isinstance(v, dict) and "version" in v:
            kind = "gitea"
    except HttpError:
        pass
    if kind is None:
        try:
            http.request("GET", f"{base}/api/v4/version", timeout=5)
            kind = "gitlab"
        except HttpError as e:
            if e.status == 401:          # GitLab wants a token even for this
                kind = "gitlab"
    remember(host, kind=kind or "none", checked=now())
    return kind


def for_host(host: str, cfg=None) -> "Forge | None":
    kind = kind_of(host, cfg)
    if kind == "github":
        return GitHub(host, cfg)
    if kind == "gitlab":
        return GitLab(host, cfg)
    if kind == "gitea":
        return Gitea(host, cfg)
    return None


class Forge:
    kind = ""

    def __init__(self, host: str, cfg=None):
        self.host = host
        self.conf = host_conf(host, cfg)
        self.base_url = (self.conf.get("url") or f"https://{host}").rstrip("/")

    # The operations each kind provides.
    def login(self) -> str: raise NotImplementedError
    def mine(self, since: str | None) -> list[Proposal]: raise NotImplementedError
    def get(self, url: str) -> Proposal | None: raise NotImplementedError
    def find(self, base: str, head: str, branch: str) -> Proposal | None: raise NotImplementedError
    def create(self, base: str, base_branch: str, head: str, branch: str, title: str,
               body: str, draft: bool = False) -> Proposal: raise NotImplementedError
    def fork(self, base: str, ssh: bool = True) -> str: raise NotImplementedError

    def _stamp(self, p: Proposal) -> Proposal:
        p.fetched = now()
        return p

    def _newest(self, ps):
        ps = list(ps)
        return max(ps, key=lambda p: (p.updated, p.number)) if ps else None


def _same(a: str, b: str) -> bool:
    return a.lower() == b.lower()


# --- GitHub (gh) ------------------------------------------------------------

def available() -> bool:
    return shutil.which("gh") is not None


def gh(*args, check=True) -> str:
    if not available():
        raise ForgeError("the GitHub CLI 'gh' is not on PATH")
    # Run outside any repo so gh uses only what we tell it.
    with tempfile.TemporaryDirectory() as tmp:
        cp = subprocess.run(["gh", *args], cwd=tmp, capture_output=True, text=True)
    if check and cp.returncode != 0:
        raise ForgeError(f"gh {' '.join(args[:3])}: {(cp.stderr or cp.stdout).strip()}")
    return (cp.stdout + ("\n" + cp.stderr if not check else "")).strip()


_GH_FIELDS = """number url state isDraft title updatedAt headRefName headRefOid
  headRepository { nameWithOwner } baseRefName baseRepository { nameWithOwner }
  mergeCommit { oid } author { login }"""

_GH_SEARCH = """query($q: String!, $after: String) {
  search(query: $q, type: ISSUE, first: 50, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { %s } } } }""" % _GH_FIELDS

_GH_ONE = """query($owner: String!, $name: String!, $n: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $n) { %s } } }""" % _GH_FIELDS

_GH_LIST = """query($owner: String!, $name: String!, $branch: String!) {
  repository(owner: $owner, name: $name) {
    pullRequests(headRefName: $branch, first: 20,
                 orderBy: {field: CREATED_AT, direction: DESC}) { nodes { %s } } } }""" % _GH_FIELDS


class GitHub(Forge):
    kind = "github"

    def _api(self, *args) -> str:
        host = [] if self.host.lower() == "github.com" else ["--hostname", self.host]
        return gh("api", *host, *args)

    def _graphql(self, query: str, **vars) -> dict:
        args = ["graphql", "-f", f"query={query}"]
        for k, v in vars.items():
            if v is not None:
                args += ["-F" if isinstance(v, int) else "-f", f"{k}={v}"]
        out = json.loads(self._api(*args) or "{}")
        if out.get("errors"):
            raise ForgeError(f"GitHub: {out['errors'][0].get('message')}")
        return out.get("data") or {}

    def _pr(self, n: dict) -> Proposal | None:
        if not n or "number" not in n:
            return None
        return self._stamp(Proposal(
            self.host, n["number"], n["url"],
            (n.get("baseRepository") or {}).get("nameWithOwner", ""), n.get("baseRefName", ""),
            (n.get("headRepository") or {}).get("nameWithOwner", ""), n.get("headRefName", ""),
            n.get("headRefOid") or "", n.get("state", "OPEN"), bool(n.get("isDraft")),
            (n.get("mergeCommit") or {}).get("oid"), n.get("updatedAt", ""),
            n.get("title", ""), (n.get("author") or {}).get("login", "")))

    def login(self) -> str:
        return self._api("user", "--jq", ".login")

    def mine(self, since=None):
        q = "is:pr author:@me sort:updated-desc"
        if since:
            q += f" updated:>={since}"
        out, after = [], None
        for _ in range(40):                 # GitHub search stops at 1000 hits
            s = self._graphql(_GH_SEARCH, q=q, after=after)["search"]
            out += [p for p in map(self._pr, s["nodes"]) if p]
            if not s["pageInfo"]["hasNextPage"]:
                break
            after = s["pageInfo"]["endCursor"]
        return out

    def get(self, url):
        m = re.search(r"/([^/]+)/([^/]+)/pull/(\d+)", url)
        if not m:
            return None
        d = self._graphql(_GH_ONE, owner=m.group(1), name=m.group(2), n=int(m.group(3)))
        return self._pr((d.get("repository") or {}).get("pullRequest"))

    def find(self, base, head, branch):
        owner, name = base.split("/", 1)
        d = self._graphql(_GH_LIST, owner=owner, name=name, branch=branch)
        nodes = ((d.get("repository") or {}).get("pullRequests") or {}).get("nodes") or []
        return self._newest(p for p in map(self._pr, nodes) if p and _same(p.head, head))

    def create(self, base, base_branch, head, branch, title, body, draft=False):
        ref = branch if _same(head, base) else f"{head.split('/')[0]}:{branch}"
        repo = base if self.host.lower() == "github.com" else f"{self.host}/{base}"
        args = ["pr", "create", "--repo", repo, "--base", base_branch, "--head", ref,
                "--title", title, "--body", body] + (["--draft"] if draft else [])
        out = gh(*args)
        m = re.search(r"https://\S+/pull/\d+", out)
        if not m:
            raise ForgeError(f"no PR URL in gh output: {out}")
        try:
            got = self.get(m.group(0))
        except ForgeError:
            got = None
        return got or self._stamp(Proposal(self.host, int(m.group(0).rsplit("/", 1)[1]),
                                           m.group(0), base, base_branch, head, branch,
                                           title=title, draft=draft, updated=now()))

    def fork(self, base, ssh=True):
        out = subprocess.run(["gh", "repo", "fork", base, "--clone=false", "--remote=false"],
                             capture_output=True, text=True)
        text = out.stdout + out.stderr
        if out.returncode != 0 and "already exists" not in text:
            raise ForgeError(f"gh repo fork {base}: {text.strip()}")
        m = re.search(r"([\w.-]+/[\w.-]+)", text.replace("github.com/", ""))
        fork = m.group(1) if m else None
        if not fork or fork.lower() == base.lower():
            raise ForgeError(f"could not tell the name of the fork of {base}: {text.strip()}")
        info = json.loads(gh("repo", "view", fork, "--json", "sshUrl,url"))
        return info["sshUrl"] if ssh else info["url"] + ".git"


# --- REST forges ------------------------------------------------------------

class _Rest(Forge):
    api = ""
    token_envs: tuple[str, ...] = ()

    def __init__(self, host, cfg=None):
        super().__init__(host, cfg)
        self._token: str | None = None

    def token(self) -> str:
        if self._token is None:
            env = self.conf.get("token_env")
            names = ([env] if env else []) + list(self.token_envs)
            self._token = next((os.environ[n] for n in names if os.environ.get(n)), None) \
                or self._cli_token() or ""
        if not self._token:
            hint = self.conf.get("token_env") or self.token_envs[0]
            raise ForgeError(f"no token for {self.host}: set ${hint} (or token_env in "
                             f'[forge.hosts."{self.host}"])')
        return self._token

    def _cli_token(self) -> str | None:
        return None

    def _auth(self) -> dict:
        raise NotImplementedError

    def call(self, method, path, data=None, ok=(200, 201, 202, 204), **params):
        try:
            status, body = http.request(method, f"{self.base_url}{self.api}{path}",
                                        self._auth(), data, params)
        except HttpError as e:
            raise ForgeError(str(e)) from None
        return body

    def pages(self, path, limit_name, size, **params):
        page = 1
        while True:
            got = self.call("GET", path, **{limit_name: size, "page": page, **params}) or []
            yield from got
            if len(got) < size or page >= 50:
                return
            page += 1


class GitLab(_Rest):
    kind = "gitlab"
    api = "/api/v4"
    token_envs = ("GITLAB_TOKEN",)

    def __init__(self, host, cfg=None):
        super().__init__(host, cfg)
        self._paths: dict[int, str] = {}

    def _cli_token(self):
        if not shutil.which("glab"):
            return None
        cp = subprocess.run(["glab", "config", "get", "token", "--host", self.host],
                            capture_output=True, text=True)
        return (cp.stdout.strip() or None) if cp.returncode == 0 else None

    def _auth(self):
        return {"PRIVATE-TOKEN": self.token()}

    def _project(self, ref) -> dict:
        return self.call("GET", f"/projects/{ref if isinstance(ref, int) else http.quote(ref)}")

    def _path(self, pid) -> str:
        if pid is None:
            return ""
        if pid not in self._paths:
            try:
                self._paths[pid] = self._project(pid)["path_with_namespace"]
            except ForgeError:
                self._paths[pid] = ""
        return self._paths[pid]

    def _mr(self, m: dict) -> Proposal:
        state = {"opened": "OPEN", "merged": "MERGED"}.get(m.get("state"), "CLOSED")
        url = m.get("web_url", "")
        base = url.split("/-/merge_requests/")[0].split("://", 1)[-1].split("/", 1)[-1]
        self._paths.setdefault(m.get("target_project_id"), base)
        return self._stamp(Proposal(
            self.host, m["iid"], url, base, m.get("target_branch", ""),
            self._path(m.get("source_project_id")), m.get("source_branch", ""),
            m.get("sha") or "", state, bool(m.get("draft") or m.get("work_in_progress")),
            m.get("merge_commit_sha") or m.get("squash_commit_sha"), m.get("updated_at", ""),
            m.get("title", ""), (m.get("author") or {}).get("username", "")))

    def login(self):
        return self.call("GET", "/user")["username"]

    def mine(self, since=None):
        return [self._mr(m) for m in self.pages("/merge_requests", "per_page", 100,
                                                scope="created_by_me", state="all",
                                                updated_after=since)]

    def get(self, url):
        m = re.search(r"://[^/]+/(.+?)/-/merge_requests/(\d+)", url)
        if not m:
            return None
        return self._mr(self.call("GET", f"/projects/{http.quote(m.group(1))}"
                                         f"/merge_requests/{m.group(2)}"))

    def find(self, base, head, branch):
        got = self.call("GET", f"/projects/{http.quote(base)}/merge_requests",
                        source_branch=branch, state="all", per_page=50) or []
        return self._newest(p for p in map(self._mr, got) if _same(p.head, head))

    def create(self, base, base_branch, head, branch, title, body, draft=False):
        target = self._project(base)["id"]
        source = target if _same(head, base) else self._project(head)["id"]
        m = self.call("POST", f"/projects/{source}/merge_requests", data={
            "source_branch": branch, "target_branch": base_branch,
            "target_project_id": target, "description": body,
            "title": f"Draft: {title}" if draft else title})
        return self._mr(m)

    def fork(self, base, ssh=True):
        try:
            p = self.call("POST", f"/projects/{http.quote(base)}/fork", data={})
        except ForgeError as e:
            if "409" not in str(e) and "already" not in str(e).lower():
                raise
            p = self._project(f"{self.login()}/{base.rsplit('/', 1)[-1]}")
        return p["ssh_url_to_repo"] if ssh else p["http_url_to_repo"]


class Gitea(_Rest):
    kind = "gitea"
    api = "/api/v1"
    token_envs = ("GITEA_TOKEN", "FORGEJO_TOKEN")

    def _cli_token(self):
        """A token from the 'tea' CLI's logins for this host."""
        import yaml
        p = Path(os.environ.get("XDG_CONFIG_HOME") or "~/.config").expanduser() / "tea" / "config.yml"
        try:
            logins = (yaml.safe_load(p.read_text()) or {}).get("logins") or []
        except (OSError, yaml.YAMLError):
            return None
        for lg in logins:
            if (lg.get("url") or "").rstrip("/").split("://")[-1].lower() == self.host.lower():
                return lg.get("token")
        return None

    def _auth(self):
        return {"Authorization": f"token {self.token()}"}

    def _pr(self, p: dict) -> Proposal:
        state = "MERGED" if p.get("merged") else ("OPEN" if p.get("state") == "open" else "CLOSED")
        head, base = p.get("head") or {}, p.get("base") or {}
        title = p.get("title", "")
        return self._stamp(Proposal(
            self.host, p["number"], p.get("html_url", ""),
            (base.get("repo") or {}).get("full_name", ""), base.get("ref", ""),
            (head.get("repo") or {}).get("full_name", ""), head.get("ref", ""),
            head.get("sha") or "", state,
            bool(p.get("draft")) or title.upper().startswith(("WIP:", "[WIP]")),
            p.get("merge_commit_sha"), p.get("updated_at", ""), title,
            (p.get("user") or {}).get("login", "")))

    def login(self):
        return self.call("GET", "/user")["login"]

    def mine(self, since=None):
        out = []
        for i in self.pages("/repos/issues/search", "limit", 50, type="pulls", created="true",
                            state="all", since=since):
            repo = (i.get("repository") or {}).get("full_name")
            if repo:
                out.append(self._pr(self.call("GET", f"/repos/{repo}/pulls/{i['number']}")))
        return out

    def get(self, url):
        m = re.search(r"://[^/]+/([^/]+/[^/]+)/pulls/(\d+)", url)
        if not m:
            return None
        return self._pr(self.call("GET", f"/repos/{m.group(1)}/pulls/{m.group(2)}"))

    def find(self, base, head, branch):
        hits = []
        for n, p in enumerate(self.pages(f"/repos/{base}/pulls", "limit", 50, state="all")):
            if (p.get("head") or {}).get("ref") == branch:
                hits.append(self._pr(p))
            if n > 500:
                break
        return self._newest(p for p in hits if _same(p.head, head))

    def create(self, base, base_branch, head, branch, title, body, draft=False):
        ref = branch if _same(head, base) else f"{head.split('/')[0]}:{branch}"
        p = self.call("POST", f"/repos/{base}/pulls", data={
            "head": ref, "base": base_branch, "body": body,
            "title": f"WIP: {title}" if draft else title})
        return self._pr(p)

    def fork(self, base, ssh=True):
        try:
            p = self.call("POST", f"/repos/{base}/forks", data={})
        except ForgeError as e:
            if "409" not in str(e):
                raise
            p = self.call("GET", f"/repos/{self.login()}/{base.rsplit('/', 1)[-1]}")
        return p["ssh_url"] if ssh else p["clone_url"]
