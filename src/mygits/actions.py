# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""Actions that move branches through their lifecycle.

Each ``plan_*`` function returns ``Step``s: a description of what would be
done to one branch, and either a function that does it or the reason it will
be skipped.  The CLI shows the plan, asks, then runs the steps.
"""

from __future__ import annotations

import fnmatch
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import forge, git
from .model import DONE, Branch, Repo, plain, record_pr


@dataclass
class Step:
    repo: Repo
    branch: str | None
    what: str
    do: Callable[[], str | None] | None = None
    skip: str | None = None


def n_(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def _match(b: Branch, patterns) -> bool:
    return not patterns or any(fnmatch.fnmatch(b.name, p) for p in patterns)


# --- fetch ------------------------------------------------------------------

def fetch(r: Repo, all_remotes: bool = False) -> str:
    names = list(r.remotes) if all_remotes else [x for x in (r.upstream, r.fork) if x]
    for n in names:
        git.run("fetch", "--prune", "--quiet", n, cwd=r.gitdir)
    if r.upstream and not git.out("symbolic-ref", "-q", f"refs/remotes/{r.upstream}/HEAD",
                                  cwd=r.gitdir):
        git.run("remote", "set-head", r.upstream, "--auto", cwd=r.gitdir, check=False)
    return "fetched " + ", ".join(names) if names else "no remotes"


# --- land -------------------------------------------------------------------

def _against(r: Repo, want: str) -> str:
    return (f"policy is {r.policy} ({r.policy_from}); use 'mygits {r.policy}', "
            f"or --override-policy to {want} anyway")


def plan_land(r: Repo, patterns, override: bool = False) -> list[Step]:
    steps = []
    for b in r.branches:
        if not _match(b, patterns) or b.ahead == 0 or b.state in DONE:
            continue
        if r.policy != "land" and not override:
            steps.append(Step(r, b.name, "land", skip=_against(r, "land")))
            continue
        base = r.base
        if not base or not r.upstream:
            steps.append(Step(r, b.name, "land", skip="no upstream default branch"))
            continue
        if b.dirty:
            steps.append(Step(r, b.name, "land", skip=f"uncommitted changes in {b.worktree}"))
            continue
        if git.is_ancestor(base, b.name, r.gitdir):
            how = f"fast-forward {r.upstream}/{r.default} by {n_(b.ahead, 'commit')}"
        elif git.merge_tree(base, b.name, r.gitdir) is None:
            steps.append(Step(r, b.name, "land",
                              skip=f"conflicts with {r.upstream}/{r.default}; "
                                   "try 'mygits expert rebase'"))
            continue
        else:
            how = f"merge {n_(b.ahead, 'commit')} into {r.upstream}/{r.default}"
        steps.append(Step(r, b.name, how, do=lambda r=r, b=b: land(r, b)))
    return steps


def land(r: Repo, b: Branch) -> str:
    gd, up, d = r.gitdir, r.upstream, r.default
    git.run("fetch", "--quiet", up, d, cwd=gd)
    base = f"refs/remotes/{up}/{d}"
    old = git.rev(base, gd)
    if git.is_ancestor(base, b.name, gd):
        new, how = git.rev(b.name, gd), "fast-forwarded"
    else:
        tree = git.merge_tree(base, b.name, gd)
        if tree is None:
            raise git.GitError(f"{b.name} now conflicts with {up}/{d}")
        msg = f"Merge branch '{b.name}' into {d}\n"
        new = git.run("commit-tree", tree, "-p", old, "-p", b.name, "-m", msg,
                      cwd=gd).stdout.strip()
        how = "merged"
    git.run("push", "--quiet", up, f"{new}:refs/heads/{d}", cwd=gd)
    git.run("fetch", "--quiet", up, d, cwd=gd)
    return f"{how} into {up}/{d}; " + _advance_local(r, new)


def _advance_local(r: Repo, new: str) -> str:
    """Move the local default branch to *new* if that is safe."""
    gd, d = r.gitdir, r.default
    if not git.ref_exists(f"refs/heads/{d}", gd):
        return "no local default branch"
    if not git.is_ancestor(f"refs/heads/{d}", new, gd):
        return f"local {d} has its own commits; left alone"
    w = r.worktree_for(d)
    wt = w.path if w else None
    if wt:
        if git.out("status", "--porcelain", "-uno", cwd=wt):
            return f"local {d} left behind: {wt} has changes"
        git.run("merge", "--quiet", "--ff-only", new, cwd=wt)
    else:
        git.run("update-ref", f"refs/heads/{d}", new, cwd=gd)
    return f"local {d} updated"


# --- propose ----------------------------------------------------------------

def plan_propose(r: Repo, patterns, cfg, opts: dict) -> list[Step]:
    steps = []
    for b in r.branches:
        if not _match(b, patterns) or b.ahead == 0 or b.state in DONE + ("tracking",):
            continue
        if r.policy != "propose" and not opts.get("override_policy"):
            steps.append(Step(r, b.name, "propose", skip=_against(r, "propose")))
            continue
        if b.is_default:
            steps.append(Step(r, b.name, "propose",
                              skip="commits on the default branch; "
                                   "use 'mygits expert branch-off' first"))
            continue
        if b.state == "closed" and not opts.get("reopen"):
            steps.append(Step(r, b.name, "propose", skip=f"PR was closed: {b.pr}"))
            continue
        if b.state == "proposed":
            continue
        if not patterns and any(fnmatch.fnmatch(b.name, g) for g in cfg.ignore_branches):
            steps.append(Step(r, b.name, "propose",
                              skip="name matches [branches] ignore; select it with -b"))
            continue
        up = git.parse_url(r.url("upstream") or "")
        if not up.is_github:
            what = f"write {n_(b.ahead, 'patch').replace('patchs', 'patches')} for {up.host or 'local'} upstream"
        elif b.pr and b.state == "unpushed":
            what = f"push {n_(b.unpushed, 'new commit')} to PR {b.pr}"
        elif b.push_remote == r.upstream:
            what = f"open PR from {b.push_ref} to {up.slug} {r.default}"
        elif _push_upstream(r, b):
            what = f"push to {r.upstream}, open PR to {up.slug} {r.default}"
        else:
            fork = r.fork or "(new fork)"
            what = f"push to {fork}, open PR to {up.slug} {r.default}"
        steps.append(Step(r, b.name, what, do=lambda r=r, b=b: propose(r, b, cfg, opts)))
    return steps


def _humanize(branch: str) -> str:
    s = re.sub(r"^(features?|fix(es)?|bugfix|topic)/", "", branch)
    s = re.sub(r"[-_/]+", " ", s).strip()
    return s[:1].upper() + s[1:]


def title_body(r: Repo, b: Branch) -> tuple[str, str]:
    raw = git.out("log", "--reverse", "--format=%s%x1f%b%x1e", f"{r.base}..{b.name}",
                  cwd=r.gitdir) or ""
    commits = [c.strip("\n").split("\x1f", 1) for c in raw.split("\x1e") if c.strip()]
    if len(commits) == 1:
        subject, body = commits[0][0], (commits[0][1] if len(commits[0]) > 1 else "")
        return subject, body.strip()
    body = "\n".join(f"- {c[0]}" for c in commits)
    return _humanize(b.name), f"Commits:\n\n{body}"


def _push_upstream(r: Repo, b: Branch) -> bool:
    """Whether to propose *b* from a branch on upstream rather than your fork:
    you may push upstream and the branch is not already on the fork."""
    return r.owned and not (r.fork and b.push_remote == r.fork)


def ensure_fork_remote(r: Repo, cfg) -> str:
    if r.fork:
        return r.fork
    up = git.parse_url(r.url("upstream"))
    url = forge.ensure_fork(up.slug)
    name = cfg.fork_remote
    if name in r.remotes and not git.same_project(r.remotes[name], url):
        name = f"{name}-{git.parse_url(url).owner}"
    if name not in r.remotes:
        git.run("remote", "add", name, url, cwd=r.gitdir)
        r.remotes[name] = url
    git.config_set("mygits.fork", name, r.gitdir)
    r.fork = name
    return name


def patch_dir(cfg, r: Repo, b: Branch) -> Path:
    base = cfg.forge.get("patch_dir") or os.environ.get("XDG_CACHE_HOME", "~/.cache") + "/mygits/patches"
    return Path(base).expanduser() / r.name / b.name.replace("/", "_")


def propose(r: Repo, b: Branch, cfg, opts: dict) -> str:
    up = git.parse_url(r.url("upstream") or "")
    if not up.is_github:
        d = patch_dir(cfg, r, b)
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.patch"):
            old.unlink()
        git.run("format-patch", "--quiet", "-o", str(d), f"{r.base}..{b.name}", cwd=r.gitdir)
        return f"patches in {d} (send with 'git send-email' or your forge's web page)"
    if b.push_remote == r.upstream or _push_upstream(r, b):
        # On upstream, or you may push there: a same-repo pull request.
        fork = r.upstream
    else:
        fork = ensure_fork_remote(r, cfg)
    target = b.push_branch if b.push_remote == fork else b.name
    push = ["push", "--quiet"]
    if opts.get("force"):
        push.append(f"--force-with-lease=refs/heads/{target}")
    git.run(*push, fork, f"refs/heads/{b.name}:refs/heads/{target}", cwd=r.gitdir)
    git.run("fetch", "--quiet", fork, cwd=r.gitdir, check=False)
    if fork != r.upstream:
        git.config_set(f"branch.{b.name}.pushRemote", fork, r.gitdir)
    owner = git.parse_url(r.remotes[fork]).owner
    if b.pr and b.pr_state == "OPEN":
        return f"pushed; PR {b.pr} updated"
    found = forge.find_pr(up.slug, owner, target)
    if found and found[1] in ("OPEN", "MERGED"):
        record_pr(r, b.name, *found)
        return f"pushed; existing PR {found[0]} ({found[1].lower()})"
    title, body = title_body(r, b)
    title = opts.get("title") or title
    body = opts.get("body") or body
    head = target if fork == r.upstream else f"{owner}:{target}"
    url = forge.create_pr(up.slug, r.default, head, title, body,
                          draft=opts.get("draft", False))
    record_pr(r, b.name, url, "OPEN")
    return f"opened {url}"


def refresh_prs(r: Repo, cfg) -> None:
    """Look up the PR state of each branch on GitHub and record it."""
    up = git.parse_url(r.url("upstream") or "")
    if not up.is_github:
        return
    for b in r.branches:
        if b.is_default or b.ahead == 0 or b.state == "tracking":
            continue
        if b.pr:
            record_pr(r, b.name, b.pr, forge.pr_state(b.pr))
            continue
        if not b.push_ref:
            continue
        owner = git.parse_url(r.remotes.get(b.push_remote, "")).owner
        found = forge.find_pr(up.slug, owner, b.push_branch)
        if found:
            record_pr(r, b.name, *found)


# --- sweep ------------------------------------------------------------------

def plan_sweep(r: Repo, patterns, opts: dict) -> list[Step]:
    steps = []
    for b in r.branches:
        if b.is_default or not _match(b, patterns) or b.state not in DONE:
            continue
        if b.worktree and r.workdir and os.path.realpath(b.worktree) == os.path.realpath(r.workdir):
            steps.append(Step(r, b.name, "delete",
                              skip=f"it is checked out in {r.workdir}; switch that to another branch"))
            continue
        users = r.users(b.worktree)
        if users:
            topics = ", ".join(plain(u) for u in users)
            steps.append(Step(r, b.name, "delete",
                              skip=f"its worktree is used by {topics}; point "
                                   f"{'them' if len(users) > 1 else 'it'} at another ref "
                                   f"first (xero source switch), then sweep"))
            continue
        if b.worktree:
            if not opts.get("worktrees"):
                steps.append(Step(r, b.name, "delete",
                                  skip=f"checked out at {b.worktree}; "
                                       "switch it away or use --worktrees"))
                continue
            if b.dirty:
                steps.append(Step(r, b.name, "delete",
                                  skip=f"uncommitted changes in {b.worktree}"))
                continue
        parts = ["delete branch"]
        if b.worktree:
            parts.append(f"worktree {b.worktree}")
        remote = _remote_copy(r, b) if not opts.get("local_only") else None
        if remote:
            parts.append(f"remote {remote[0]}/{remote[1]}")
        steps.append(Step(r, b.name, ", ".join(parts),
                          do=lambda r=r, b=b, rc=remote: sweep(r, b, rc)))
    return steps


def _remote_copy(r: Repo, b: Branch) -> tuple[str, str] | None:
    """The pushed copy of *b* that sweeping may delete: on your fork, or on an
    owned upstream (never someone else's)."""
    if not b.push_ref:
        return None
    rem, name = b.push_remote, b.push_branch
    if rem == r.fork or (rem == r.upstream and r.owned and name != r.default):
        return rem, name
    return None


def sweep(r: Repo, b: Branch, remote) -> str:
    gd = r.gitdir
    if git.rev(f"refs/heads/{b.name}", gd) != b.sha:
        raise git.GitError("branch moved since it was checked")
    done = []
    if remote:
        git.run("push", "--quiet", remote[0], "--delete", remote[1], cwd=gd, check=False)
        done.append(f"{remote[0]}/{remote[1]}")
    if b.worktree:
        git.run("worktree", "remove", b.worktree, cwd=gd)
        done.append(b.worktree)
    git.run("branch", "-D", b.name, cwd=gd)
    done.append("local branch")
    return "deleted " + ", ".join(done)


# --- expert: rebase, branch-off ---------------------------------------------

def plan_rebase(r: Repo, patterns, push: bool) -> list[Step]:
    steps = []
    for b in r.branches:
        if b.is_default or not _match(b, patterns) or b.state not in (
                "local", "unpushed", "pushed", "proposed", "closed"):
            continue
        if b.behind == 0:
            continue
        if b.dirty:
            steps.append(Step(r, b.name, "rebase", skip=f"uncommitted changes in {b.worktree}"))
            continue
        what = f"rebase {n_(b.ahead, 'commit')} onto {r.upstream}/{r.default} (+{b.behind})"
        if push and b.push_ref:
            what += f", force-push to {b.push_ref}"
        steps.append(Step(r, b.name, what, do=lambda r=r, b=b: rebase(r, b, push)))
    return steps


def rebase(r: Repo, b: Branch, push: bool) -> str:
    gd = r.gitdir
    tmp = None
    wt = b.worktree
    if not wt:
        tmp = tempfile.mkdtemp(prefix="mygits-rebase-")
        wt = os.path.join(tmp, "wt")
        git.run("worktree", "add", "--quiet", wt, b.name, cwd=gd)
    try:
        cp = git.run("rebase", "--quiet", r.base, cwd=wt, check=False)
        if cp.returncode != 0:
            git.run("rebase", "--abort", cwd=wt, check=False)
            raise git.GitError("conflicts; rebase by hand in a checkout of " + b.name)
    finally:
        if tmp:
            git.run("worktree", "remove", "--force", wt, cwd=gd, check=False)
            os.rmdir(tmp)
    msg = "rebased"
    if push and b.push_ref:
        git.run("push", "--quiet", f"--force-with-lease=refs/heads/{b.push_branch}",
                b.push_remote, f"refs/heads/{b.name}:refs/heads/{b.push_branch}", cwd=gd)
        msg += f", pushed to {b.push_ref}"
    return msg


def plan_branch_off(r: Repo, new: str) -> list[Step]:
    d = next((b for b in r.branches if b.is_default), None)
    if not d or d.ahead == 0:
        return []
    if git.ref_exists(f"refs/heads/{new}", r.gitdir):
        return [Step(r, d.name, "branch-off", skip=f"branch {new} already exists")]
    what = f"move {n_(d.ahead, 'commit')} from {d.name} to new branch {new}, reset {d.name} to {r.base.removeprefix('refs/remotes/')}"
    return [Step(r, d.name, what, do=lambda: branch_off(r, d, new))]


def branch_off(r: Repo, d: Branch, new: str) -> str:
    gd = r.gitdir
    if d.worktree:
        git.run("switch", "--quiet", "-c", new, cwd=d.worktree)
        git.run("branch", "-f", d.name, r.base, cwd=gd)
        return f"{d.worktree} now on {new}"
    git.run("branch", new, d.name, cwd=gd)
    git.run("branch", "-f", d.name, r.base, cwd=gd)
    return f"created {new}"
