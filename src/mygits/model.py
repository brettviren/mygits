# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""The mygits model: repos, their worktrees and branches, remote roles and
the state of each branch.

A *repo* is one git repository (one common git dir).  It has *branches*
(``refs/heads/*``) and *worktrees*, the checkouts of it on disk: the main
one (none if bare) and any linked ones (``git worktree add``), each on a
branch or detached at a commit.  A xero area is one bare repo per project
with a linked worktree per branch, which its topics link to.

Selecting picks repos, and may narrow a repo to some of its worktrees and
branches (its *focus*): a path inside or above a linked worktree selects that
worktree and its branch, a group made with a ref (a xero topic) selects that
ref's branch and worktree.  Anything that names the repo as a whole (its
name, its git dir or main checkout, a group without a ref, ``-a``) selects
all of it; the union of selectors keeps the widest.

Two of a repo's remotes play *roles*:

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

A detached worktree has no branch; it is ``detached`` when it holds commits
no branch, remote branch or tag has (work that is easy to lose), else
``clean``.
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
    "clean":    "the default branch, or a detached checkout, with nothing upstream lacks",
    "detached": "a checkout of no branch, with commits no branch or tag has",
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
    pr: str | None = None          # its proposal's URL (pull or merge request)
    pr_state: str | None = None    # OPEN, CLOSED or MERGED
    pr_seen: str | None = None     # when the proposal was last fetched (from the cache)
    pr_note: str | None = None     # why that may be stale, if it may

    @property
    def push_remote(self) -> str | None:
        return self.push_ref.split("/", 1)[0] if self.push_ref else None

    @property
    def push_branch(self) -> str | None:
        return self.push_ref.split("/", 1)[1] if self.push_ref else None


@dataclass
class Worktree:
    """A checkout of a repo: the main one or a linked one."""
    path: str
    head: str | None = None          # the commit checked out
    branch: str | None = None        # None when detached
    main: bool = False               # the repo's main checkout
    dirty: bool = False
    state: str | None = None         # for a detached one: 'detached' or 'clean'
    ahead: int = 0
    behind: int = 0


@dataclass
class Repo:
    name: str
    gitdir: Path                       # the common git dir
    workdir: Path | None               # main checkout, None if bare
    sources: list[str] = field(default_factory=list)
    scopes: list[str] = field(default_factory=list)       # names of those sources
    memberships: set[tuple[str, str]] = field(default_factory=set)   # (group, source)
    refs: dict[str, str] = field(default_factory=dict)   # GROUP@SOURCE -> ref
    remotes: dict[str, str] = field(default_factory=dict)
    upstream: str | None = None
    fork: str | None = None
    owned: bool = False
    policy: str = "propose"
    policy_from: str = ""
    default: str | None = None
    places: dict[str, str] = field(default_factory=dict)  # GROUP@SOURCE -> worktree path
    problems: list[str] = field(default_factory=list)
    # Set by select(): None for the whole repo, else the branch names and
    # worktree paths (absolute) it is narrowed to.
    focus: set[str] | None = None
    # Set by analyze().
    worktrees: list[Worktree] = field(default_factory=list)   # all of them
    all_branches: list[Branch] = field(default_factory=list)
    branches: list[Branch] = field(default_factory=list)      # those in focus
    detached: list[Worktree] = field(default_factory=list)    # detached ones in focus

    @property
    def path(self) -> Path:
        """Where to run commands: the checkout, else the bare git dir."""
        return self.workdir or self.gitdir

    @property
    def home(self) -> list[Path]:
        """Where the repo as a whole lives: its git dir and main checkout."""
        return [self.gitdir] + ([self.workdir] if self.workdir else [])

    @property
    def linked(self) -> list[Path]:
        """The paths of its linked worktrees (read without running git)."""
        out = []
        try:
            for d in (self.gitdir / "worktrees").iterdir():
                try:
                    out.append(Path((d / "gitdir").read_text().strip()).parent)
                except OSError:
                    pass
        except OSError:
            pass
        return out

    @property
    def locations(self) -> list[Path]:
        """Where the repo lives on disk: git dir, main checkout, other worktrees."""
        return self.home + self.linked

    def users(self, path: str | None) -> list[str]:
        """The groups (GROUP@SOURCE, eg xero topics) that link to worktree *path*."""
        if not path:
            return []
        rp = os.path.realpath(path)
        return sorted(q for q, p in self.places.items() if os.path.realpath(p) == rp)

    def worktree_for(self, branch: str) -> Worktree | None:
        return next((w for w in self.worktrees if w.branch == branch), None)

    @property
    def groups(self) -> set[str]:
        """Group names, whichever source made them."""
        return {g for g, _ in self.memberships}

    @property
    def qgroups(self) -> list[str]:
        """Group names qualified by the source that made them: GROUP@SOURCE."""
        return sorted(f"{g}@{s}" for g, s in self.memberships)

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
                 groups=sorted(self.groups), qgroups=self.qgroups, kind=self.kind,
                 focus=sorted(self.focus) if self.focus is not None else None)
        del d["memberships"], d["all_branches"]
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


def discover(cfg) -> list[sources.Found]:
    """What the config's sources yield, or without a config the current directory."""
    if cfg.exists:
        return sources.from_config(cfg)
    found = sources.scan(Path.cwd(), 3, "cwd")
    for f in found:
        f.scope = "cwd"
    return found


def load(cfg, found: list[sources.Found] | None = None, jobs: int = 8) -> list[Repo]:
    """All repos the config knows about, roles detected, branches not analyzed."""
    if found is None:
        found = discover(cfg)
    with ThreadPoolExecutor(jobs) as ex:
        located = list(ex.map(lambda f: _locate(f.path), found))
    repos = merge(cfg, found, located)
    owners = cfg.owners()
    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(lambda r: detect_roles(r, cfg, owners), repos))
    return repos


def merge(cfg, found: list[sources.Found], located) -> list[Repo]:
    """One repo per git dir, named and grouped, from what was *found* and the
    _locate() of each."""
    by_dir: dict[Path, Repo] = {}
    for f, loc in zip(found, located):
        if loc is None:
            continue
        gd, wd = loc
        r = by_dir.get(gd)
        if r is None:
            r = by_dir[gd] = Repo(f.name, gd, wd)
        elif f.scope == sources.CONFIG_SCOPE:
            r.name = f.name            # a name given in [repos.NAME] wins
        if f.source not in r.sources:
            r.sources.append(f.source)
            r.scopes.append(f.scope)
        r.memberships |= {(g, f.scope) for g in f.groups}
        r.memberships |= {(g, sources.CONFIG_SCOPE) for g in f.tags}
        r.refs.update({f"{g}@{f.scope}": ref for g, ref in f.refs.items()})
        r.places.update({f"{g}@{f.scope}": p for g, p in f.places.items()})
    repos = list(by_dir.values())
    # Distinct repos with one name: qualify with their source (NAME@SOURCE),
    # else, from one source, with the parent directory.
    names: dict[str, list[Repo]] = {}
    for r in repos:
        names.setdefault(r.name, []).append(r)
    for same in names.values():
        if len(same) > 1:
            by_scope = {r.scopes[0] for r in same}
            for r in same:
                if len(by_scope) == len(same):
                    r.name = f"{r.name}@{r.scopes[0]}"
                else:
                    r.name = f"{(r.workdir or r.gitdir).parent.name}/{r.name}"
    for gname, pats in cfg.groups.items():
        for r in repos:
            if any(_name_match(r, p) for p in pats):
                r.memberships.add((gname, sources.CONFIG_SCOPE))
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

def plain(name: str) -> str:
    """A repo or group name without its @SOURCE qualifier."""
    return name.rsplit("@", 1)[0]


def _name_match(r: Repo, pat: str) -> bool:
    """A repo name glob; without '@' it also matches a qualified name's plain part."""
    return fnmatch.fnmatchcase(r.name, pat) or (
        "@" not in pat and fnmatch.fnmatchcase(plain(r.name), pat))


def _group_hits(r: Repo, pat: str) -> list[str]:
    """The GROUP@SOURCE memberships of *r* a group glob matches: GROUP@SOURCE
    matches that source's group only, a plain GROUP whichever source made it."""
    return [q for q in r.qgroups
            if fnmatch.fnmatchcase(q if "@" in pat else plain(q), pat)]


def _group_match(r: Repo, pat: str) -> bool:
    return bool(_group_hits(r, pat))


def _group_focus(r: Repo, pat: str):
    """How group glob *pat* selects *r*: None (not), True (whole) or, for
    groups that use one worktree of it (a xero topic's link), the set of their
    refs and worktree paths."""
    hits = _group_hits(r, pat)
    if not hits:
        return None
    keys = set()
    for q in hits:
        if q not in r.places:       # not a worktree of a shared repo
            return True
        keys |= {k for k in (r.refs.get(q), r.places[q]) if k}
    return keys


def _within(p: str, root: str) -> bool:
    return p == root or p.startswith(root.rstrip(os.sep) + os.sep)


def expand_root(root, depth: int = 3, budget: int = 5000) -> list[str]:
    """*root* as real paths: itself (first), plus where directory symlinks
    found under it lead (a xero topic's source/NAME links to the repo's
    worktree).  Looks *depth* levels down, at most *budget* directories,
    skipping hidden ones."""
    first = os.path.realpath(root)
    out = {first}
    todo = [(str(root), 1)]
    while todo and budget > 0:
        d, level = todo.pop()
        budget -= 1
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_symlink():
                    if e.is_dir():
                        out.add(os.path.realpath(e.path))
                elif level < depth and e.is_dir():
                    todo.append((e.path, level + 1))
            except OSError:
                pass
    return [first] + sorted(out - {first})


def path_focus(r: Repo, roots: list[str], under: bool = True):
    """How real paths *roots* select *r*: None (not), True (whole) or a set
    of linked worktree paths.  The whole repo when its git dir or main
    checkout is under a root (if *under*) or holds the first root; a linked
    worktree when it is under a root or holds the first root."""
    home = [os.path.realpath(x) for x in r.home]
    linked = [os.path.realpath(x) for x in r.linked]
    first = roots[0]
    held = [w for w in linked if _within(first, w)]
    if held:
        return {max(held, key=len)}
    if any(_within(first, h) for h in home):
        return True
    if not under:
        return None
    if any(_within(h, root) for h in home for root in roots):
        return True
    keys = {w for w in linked if any(_within(w, root) for root in roots)}
    return keys or None


def at_path(r: Repo, roots: list[str]) -> bool:
    """Whether *r* lives under any of *roots* (real paths), or holds the first."""
    return path_focus(r, roots) is not None


def select(repos: list[Repo], patterns=(), groups=(), everything=False,
           paths=()) -> list[Repo]:
    """The union of: repos matching a name glob or path in *patterns*, repos
    in any of *groups*, repos under (or holding) any of *paths*, and all of
    them if *everything*.  Sets each chosen repo's ``focus``: None for the
    whole repo, else the worktrees and branches selected.

    A pattern that is an existing path selects the repo (or the linked
    worktree) holding it, so ``.`` means the checkout you are in.
    """
    if everything:
        for r in repos:
            r.focus = None
        return list(repos)
    if not (patterns or groups or paths):
        return []
    expanded = [expand_root(p) for p in paths]
    held = [os.path.realpath(p) for p in patterns
            if os.path.exists(p) and ("/" in p or p in (".", ".."))]
    chosen = []
    for r in repos:
        ways = [True for p in patterns if _name_match(r, p)]
        ways += [path_focus(r, [h], under=False) for h in held]
        ways += [_group_focus(r, g) for g in groups]
        ways += [path_focus(r, roots) for roots in expanded]
        ways = [w for w in ways if w is not None]
        if not ways:
            continue
        r.focus = None if True in ways else set().union(*ways)
        chosen.append(r)
    return chosen


def is_glob(s: str) -> bool:
    return any(c in s for c in "*?[")


def ambiguities(repos: list[Repo], patterns=(), groups=()) -> list[str]:
    """Notes for plain names that stand for things from several sources."""
    notes = []
    for g in groups:
        if "@" in g or is_glob(g):
            continue
        scopes = sorted({s for r in repos for x, s in r.memberships if x == g})
        if len(scopes) > 1:
            notes.append(f"group {g!r} comes from {len(scopes)} sources; using all of "
                         f"{', '.join(f'{g}@{s}' for s in scopes)}; give GROUP@SOURCE "
                         "to pick one")
    for p in patterns:
        if "@" in p or is_glob(p):
            continue
        hits = sorted(r.name for r in repos if r.name != p and plain(r.name) == p)
        if len(hits) > 1:
            notes.append(f"repo name {p!r} matches {len(hits)} repos: {', '.join(hits)}; "
                         "give NAME@SOURCE to pick one")
    return notes


# --- branch analysis --------------------------------------------------------

def list_worktrees(r: Repo) -> list[Worktree]:
    """The repo's checkouts, main one first (none if bare)."""
    out = git.out("worktree", "list", "--porcelain", cwd=r.gitdir) or ""
    wts: list[Worktree] = []
    for i, block in enumerate(out.split("\n\n")):
        w = None
        for line in block.splitlines():
            if line.startswith("worktree "):
                w = Worktree(line[9:], main=i == 0)
            elif w is None:
                continue
            elif line == "bare":
                w = None
                break
            elif line.startswith("HEAD "):
                w.head = line[5:]
            elif line.startswith("branch "):
                w.branch = line[7:].removeprefix("refs/heads/")
        if w is not None:
            wts.append(w)
    return wts


def in_focus(r: Repo, wts: list[Worktree]) -> tuple[set[str] | None, list[Worktree]]:
    """(branch names, worktrees) the focus selects; names None means all."""
    if r.focus is None:
        return None, wts
    paths = {os.path.realpath(k) for k in r.focus if k.startswith("/")}
    picked = [w for w in wts if os.path.realpath(w.path) in paths]
    names = {k for k in r.focus if not k.startswith("/")}
    names |= {w.branch for w in picked if w.branch}
    picked += [w for w in wts if w.branch in names and w not in picked]
    return names, picked


def analyze(r: Repo) -> Repo:
    """Fill in ``r.worktrees``, ``r.all_branches`` with the state of every local
    branch, and the focused ``r.branches`` and ``r.detached``."""
    gd = r.gitdir
    r.worktrees = list_worktrees(r)
    base = r.base
    fmt = "%(refname:short)%09%(objectname)%09%(upstream)"
    rows = git.lines("for-each-ref", f"--format={fmt}", "refs/heads", cwd=gd)
    push_default = git.config_get("remote.pushDefault", gd)
    branches = []
    for row in rows:
        name, sha, tracking = (row.split("\t") + ["", ""])[:3]
        b = Branch(name, sha, is_default=(name == r.default))
        w = r.worktree_for(name)
        b.worktree = w.path if w else None
        if b.worktree and os.path.isdir(b.worktree):
            b.dirty = w.dirty = bool(git.out("status", "--porcelain", cwd=b.worktree))
        b.pr = git.config_get(f"branch.{name}.mygits-pr", gd)
        b.pr_state = git.config_get(f"branch.{name}.mygits-pr-state", gd)
        if base:
            b.ahead = git.count(f"{base}..{name}", gd)
            b.behind = git.count(f"{name}..{base}", gd)
        _find_push(r, b, tracking, push_default, base)
        b.state = _state(r, b, base)
        branches.append(b)
    r.all_branches = branches
    names, picked = in_focus(r, r.worktrees)
    r.branches = branches if names is None else [b for b in branches if b.name in names]
    r.detached = [w for w in picked if not w.branch]
    for w in r.detached:
        if os.path.isdir(w.path):
            w.dirty = bool(git.out("status", "--porcelain", cwd=w.path))
        if base and w.head:
            w.ahead = git.count(f"{base}..{w.head}", gd)
            w.behind = git.count(f"{w.head}..{base}", gd)
        lost = w.head and git.out("rev-list", "--count", w.head, "--not", "--branches",
                                  "--remotes", "--tags", cwd=gd) not in (None, "0")
        w.state = "detached" if lost else "clean"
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
