# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""The mygits model: repos, remote roles and the state of each branch.

A *repo* is one git repository, however many checkouts (worktrees) it has.
Two of its remotes play *roles*:

- ``upstream`` :: the canonical project.  Its default branch is the *base*
  that all work is measured against.
- ``fork``     :: your copy, where you push when you may not push upstream.

A repo is *owned* when you may push to its upstream (it belongs to you or an
org you list).  Its *policy* says how work reaches upstream's default branch:
``land`` (push it there) or ``propose`` (a pull request).  The policy comes
from, first hit wins: the command line (``--override-policy``), the repo
(git config ``mygits.policy`` or ``[repos.NAME] policy``), the config's
``[policy]`` table (``owner/name`` keys, then ``owner`` keys), else ``land``
if owned and ``propose`` if not.  Roles are detected from remote URLs and may
be pinned with git config ``mygits.upstream``, ``mygits.fork``,
``mygits.owned``, ``mygits.policy`` and ``mygits.default`` (see ``mygits
repos set``).

Each local branch has a *state*, its place in the life of a change:

    local -> unpushed -> pushed -> proposed -> merged/absorbed
"""

from __future__ import annotations

import fnmatch
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import git, sources
from .config import POLICIES

# Branch states, in lifecycle order, with one-line meanings.
STATES = {
    "local":    "commits exist only in this repo",
    "unpushed": "pushed once, but has newer local commits",
    "pushed":   "all commits are on a remote branch; no pull request yet",
    "proposed": "a pull request is open",
    "closed":   "its pull request was closed without merging",
    "merged":   "its pull request was merged",
    "absorbed": "upstream's default branch already has all its changes",
    "tracking": "a copy of someone else's upstream branch (not your work)",
    "clean":    "the default branch, with nothing upstream lacks",
}
# States that represent your work not yet upstream.
WORK = ("local", "unpushed", "pushed", "proposed", "closed")
# States whose branch may be deleted.
DONE = ("absorbed", "merged")


@dataclass
class Branch:
    name: str
    sha: str
    state: str = "clean"
    is_default: bool = False
    ahead: int = 0             # commits base lacks
    behind: int = 0            # commits base has that this lacks
    push_ref: str | None = None    # eg "fork/topic", where its commits were pushed
    unpushed: int | None = None    # commits not on push_ref
    worktree: str | None = None
    dirty: bool = False
    pr: str | None = None
    pr_state: str | None = None

    @property
    def push_remote(self) -> str | None:
        return self.push_ref.split("/", 1)[0] if self.push_ref else None

    @property
    def push_branch(self) -> str | None:
        return self.push_ref.split("/", 1)[1] if self.push_ref else None


@dataclass
class Repo:
    name: str
    gitdir: Path                       # the common git dir
    workdir: Path | None               # main checkout, None if bare
    sources: list[str] = field(default_factory=list)
    groups: set[str] = field(default_factory=set)
    refs: dict[str, str] = field(default_factory=dict)   # group -> ref
    remotes: dict[str, str] = field(default_factory=dict)
    upstream: str | None = None
    fork: str | None = None
    owned: bool = False
    policy: str = "propose"
    policy_from: str = ""
    default: str | None = None
    worktrees: dict[str, str] = field(default_factory=dict)  # branch -> path
    problems: list[str] = field(default_factory=list)
    branches: list[Branch] = field(default_factory=list)

    @property
    def path(self) -> Path:
        """Where to run commands: the checkout, else the bare git dir."""
        return self.workdir or self.gitdir

    @property
    def kind(self) -> str:
        """Short for the policy: 'land' or 'propose'."""
        return self.policy

    @property
    def base(self) -> str | None:
        """The ref all work is measured against."""
        if not self.default:
            return None
        if self.upstream:
            r = f"refs/remotes/{self.upstream}/{self.default}"
            if git.ref_exists(r, self.gitdir):
                return r
        r = f"refs/heads/{self.default}"
        return r if git.ref_exists(r, self.gitdir) else None

    def url(self, role: str) -> str | None:
        r = getattr(self, role)
        return self.remotes.get(r) if r else None

    def git(self, *args, check=True):
        return git.run(*args, cwd=self.gitdir, check=check)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.update(gitdir=str(self.gitdir), workdir=str(self.workdir) if self.workdir else None,
                 groups=sorted(self.groups), kind=self.kind)
        return d


# --- discovery --------------------------------------------------------------

def _locate(p: Path) -> tuple[Path, Path | None] | None:
    """(common git dir, main checkout or None) of a repo path."""
    common = git.out("rev-parse", "--git-common-dir", cwd=p)
    if common is None:
        return None
    gd = (p / common).resolve()
    if git.out("rev-parse", "--is-bare-repository", cwd=gd) == "true":
        return gd, None
    top = git.out("rev-parse", "--show-toplevel", cwd=gd.parent)
    return gd, (Path(top).resolve() if top else gd.parent)


def load(cfg, found: list[sources.Found] | None = None, jobs: int = 8) -> list[Repo]:
    """All repos the config knows about, roles detected, branches not analyzed."""
    if found is None:
        found = sources.from_config(cfg) if cfg.exists else sources.scan(Path.cwd(), 3, "cwd")
    with ThreadPoolExecutor(jobs) as ex:
        located = list(ex.map(lambda f: _locate(f.path), found))
    by_dir: dict[Path, Repo] = {}
    for f, loc in zip(found, located):
        if loc is None:
            continue
        gd, wd = loc
        r = by_dir.get(gd)
        if r is None:
            r = by_dir[gd] = Repo(f.name, gd, wd)
        if f.source not in r.sources:
            r.sources.append(f.source)
        r.groups |= f.groups
        r.refs.update(f.refs)
    repos = list(by_dir.values())
    # Distinct repos with one name: qualify with the parent directory.
    names: dict[str, list[Repo]] = {}
    for r in repos:
        names.setdefault(r.name, []).append(r)
    for same in names.values():
        if len(same) > 1:
            for r in same:
                parent = (r.workdir or r.gitdir).parent.name
                r.name = f"{parent}/{r.name}"
    owners = cfg.owners()
    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(lambda r: detect_roles(r, cfg, owners), repos))
    for gname, pats in cfg.groups.items():
        for r in repos:
            if any(fnmatch.fnmatch(r.name, p) for p in pats):
                r.groups.add(gname)
    return sorted(repos, key=lambda r: r.name)


def _owner(url: str) -> str:
    return git.parse_url(url).owner.lower()


def remote_url(name: str, gd) -> str:
    """A remote's URL as written, unless that is an alias (eg 'gh:o/n') that
    git expands (url.<base>.insteadOf) into a real URL."""
    raw = git.config_get(f"remote.{name}.url", gd) or ""
    expanded = git.out("remote", "get-url", name, cwd=gd) or raw
    return raw if "." in git.parse_url(raw).host else expanded


def detect_roles(r: Repo, cfg, owners: set[str]) -> None:
    gd = r.gitdir
    for name in git.lines("remote", cwd=gd):
        r.remotes[name] = remote_url(name, gd)
    over = cfg.repos.get(r.name, {})

    def pinned(key):
        return git.config_get(f"mygits.{key}", gd) or over.get(key)

    up, fork = pinned("upstream"), pinned("fork")
    rem = r.remotes
    if not up and rem:
        if "upstream" in rem:
            up = "upstream"
        else:
            foreign = [n for n in rem if _owner(rem[n]) not in owners and n != fork]
            if foreign:
                up = "origin" if "origin" in foreign else foreign[0]
            else:
                up = "origin" if "origin" in rem else next(iter(rem))
    if not fork and up:
        upo = _owner(rem.get(up, ""))
        mine = [n for n in rem if n != up and _owner(rem[n]) in owners - {upo}]
        prefer = [cfg.fork_remote, "fork", "mine", "origin"]
        mine.sort(key=lambda n: prefer.index(n) if n in prefer else len(prefer))
        fork = mine[0] if mine else None
    r.upstream = up if up in rem else None
    r.fork = fork if fork in rem else None
    if up and up not in rem:
        r.problems.append(f"upstream remote {up!r} does not exist")
    owned = pinned("owned")
    if owned is None:
        r.owned = bool(r.upstream) and _owner(rem[r.upstream]) in owners
    else:
        r.owned = str(owned).lower() in ("1", "true", "yes", "on")
    if not r.upstream:
        r.problems.append("no remotes")
        if r.owned is False and pinned("owned") is None:
            r.owned = True     # a purely local repo is yours
    _set_policy(r, cfg, pinned)
    r.default = pinned("default") or _default_branch(r)
    if not r.default:
        r.problems.append("cannot tell the default branch; set it with 'mygits repos set'")
    elif r.upstream and not git.ref_exists(f"refs/remotes/{r.upstream}/{r.default}", gd):
        r.problems.append(f"no {r.upstream}/{r.default}; try 'mygits fetch'")


def _set_policy(r: Repo, cfg, pinned) -> None:
    p, src = pinned("policy"), "repo setting"
    if not p and r.upstream:
        u = git.parse_url(r.remotes[r.upstream])
        hit = cfg.policy_for(u.owner, u.name) if u.owner else None
        if hit:
            p, src = hit[0], f"[policy] {hit[1]}"
    if p and p not in POLICIES:
        r.problems.append(f"unknown policy {p!r} ({src}); use 'land' or 'propose'")
        p = None
    if not p:
        p, src = ("land", "owned") if r.owned else ("propose", "not owned")
    r.policy, r.policy_from = p, src
    if p == "land":
        r.owned = True         # landing means you may push upstream


GUESS_DEFAULTS = ("main", "master", "develop", "trunk")


def _default_branch(r: Repo) -> str | None:
    gd = r.gitdir
    if r.upstream:
        head = git.out("symbolic-ref", "-q", f"refs/remotes/{r.upstream}/HEAD", cwd=gd)
        if head:
            return head.split(f"refs/remotes/{r.upstream}/", 1)[1]
        # Unknown: guess the most recently active of the usual names.
        refs = [f"refs/remotes/{r.upstream}/{b}" for b in GUESS_DEFAULTS]
        rows = git.lines("for-each-ref", "--sort=-committerdate",
                         "--format=%(refname)", *refs, cwd=gd)
        if rows:
            if len(rows) > 1:
                r.problems.append(f"default branch guessed; 'mygits fetch' asks {r.upstream}")
            return rows[0].removeprefix(f"refs/remotes/{r.upstream}/")
    head = git.out("symbolic-ref", "-q", "--short", "HEAD", cwd=gd)
    if head and git.ref_exists(f"refs/heads/{head}", gd):
        return head
    for b in ("main", "master", "develop"):
        if git.ref_exists(f"refs/heads/{b}", gd):
            return b
    return None


# --- selection --------------------------------------------------------------

def select(repos: list[Repo], patterns=(), groups=(), everything=False) -> list[Repo]:
    """Repos matching any name glob or path in *patterns*, or in any of *groups*.

    A pattern that is an existing path selects the repo holding it (so ``.``
    means the repo you are in).  With nothing given, select all only if
    *everything*.
    """
    if not patterns and not groups:
        return list(repos) if everything else []
    chosen = []
    paths = []
    for p in patterns:
        if os.path.exists(p) and ("/" in p or p in (".", "..")):
            loc = _locate(Path(p).resolve())
            if loc:
                paths.append(loc[0])
    for r in repos:
        if (any(fnmatch.fnmatch(r.name, p) for p in patterns)
                or r.gitdir in paths
                or any(g in r.groups or any(fnmatch.fnmatch(x, g) for x in r.groups)
                       for g in groups)):
            chosen.append(r)
    return chosen


# --- branch analysis --------------------------------------------------------

def _worktrees(r: Repo) -> tuple[dict[str, str], list[str]]:
    """(branch -> worktree path, all worktree paths)."""
    out = git.out("worktree", "list", "--porcelain", cwd=r.gitdir) or ""
    by_branch, paths = {}, []
    cur = None
    for line in out.splitlines():
        if line.startswith("worktree "):
            cur = line[9:]
        elif line == "bare":
            cur = None
        elif line.startswith("branch ") and cur:
            by_branch[line[7:].removeprefix("refs/heads/")] = cur
        if line.startswith("HEAD ") and cur:
            paths.append(cur)
    return by_branch, paths


def analyze(r: Repo) -> Repo:
    """Fill in ``r.branches`` with the state of every local branch."""
    gd = r.gitdir
    r.worktrees, _ = _worktrees(r)
    base = r.base
    fmt = "%(refname:short)%09%(objectname)%09%(upstream)"
    rows = git.lines("for-each-ref", f"--format={fmt}", "refs/heads", cwd=gd)
    push_default = git.config_get("remote.pushDefault", gd)
    branches = []
    for row in rows:
        name, sha, tracking = (row.split("\t") + ["", ""])[:3]
        b = Branch(name, sha, is_default=(name == r.default))
        b.worktree = r.worktrees.get(name)
        if b.worktree and os.path.isdir(b.worktree):
            b.dirty = bool(git.out("status", "--porcelain", cwd=b.worktree))
        b.pr = git.config_get(f"branch.{name}.mygits-pr", gd)
        b.pr_state = git.config_get(f"branch.{name}.mygits-pr-state", gd)
        if base:
            b.ahead = git.count(f"{base}..{name}", gd)
            b.behind = git.count(f"{name}..{base}", gd)
        _find_push(r, b, tracking, push_default, base)
        b.state = _state(r, b, base)
        branches.append(b)
    r.branches = branches
    return r


def _find_push(r: Repo, b: Branch, tracking: str, push_default, base) -> None:
    cands = []
    if tracking.startswith("refs/remotes/"):
        cands.append(tracking)
    push_remote = git.config_get(f"branch.{b.name}.pushRemote", r.gitdir) or push_default
    for rem in (push_remote, r.fork, r.upstream):
        if rem:
            cands.append(f"refs/remotes/{rem}/{b.name}")
    for c in cands:
        if c == base:
            continue
        rem = c.removeprefix("refs/remotes/").split("/", 1)[0]
        if rem not in (r.fork, r.upstream, push_remote):
            continue
        if git.ref_exists(c, r.gitdir):
            b.push_ref = c.removeprefix("refs/remotes/")
            b.unpushed = git.count(f"{c}..{b.name}", r.gitdir)
            return


def _state(r: Repo, b: Branch, base) -> str:
    if b.is_default:
        if b.ahead == 0:
            return "clean"
    elif base and b.ahead == 0:
        return "absorbed"
    if b.pr_state == "MERGED":
        return "merged"
    if base and not b.is_default and git.absorbed(base, b.name, r.gitdir):
        return "absorbed"
    if b.push_ref is None:
        return "local"
    if b.unpushed:
        return "unpushed"
    if b.push_remote == r.upstream and not b.pr \
            and not _authored_by_me(r, base, b.name):
        return "tracking"
    if b.pr_state == "OPEN":
        return "proposed"
    if b.pr_state == "CLOSED":
        return "closed"
    return "pushed"


def _authored_by_me(r: Repo, base, branch) -> bool:
    if not base:
        return False
    me = git.config_get("user.email", r.gitdir)
    if not me:
        return False
    return bool(git.out("log", "-1", "--format=%H", f"--author=<{me}>", f"{base}..{branch}",
                        cwd=r.gitdir))


def analyze_all(repos: list[Repo], jobs: int = 8) -> list[Repo]:
    with ThreadPoolExecutor(jobs) as ex:
        return list(ex.map(analyze, repos))


def record_pr(r: Repo, branch: str, url: str | None, state: str | None) -> bool:
    """Remember a branch's PR in git config.  False if that cannot be written."""
    for b in r.branches:
        if b.name == branch:
            b.pr, b.pr_state = url, state
    try:
        git.config_set(f"branch.{branch}.mygits-pr", url, r.gitdir)
        git.config_set(f"branch.{branch}.mygits-pr-state", state, r.gitdir)
    except git.GitError:
        return False
    return True
