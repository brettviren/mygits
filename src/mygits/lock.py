# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""Lock files: the exact commit of each repo in a set.

    [repos.NAME]
    url = "<upstream clone URL>"
    ref = "<branch or tag the commit was taken from>"
    commit = "<sha>"
    on = "upstream" | "fork" | "local"   # where the commit can be fetched
    fork = "<fork clone URL>"            # when on = "fork"
    fork_ref = "<branch on the fork holding it>"

A commit that is ``local`` is reproducible only on this machine.
"""

from __future__ import annotations

import datetime
import fnmatch
from pathlib import Path

import tomlkit

from . import git
from .model import Repo, in_focus, list_worktrees, plain


def _ref_for(r: Repo, groups) -> str:
    """The ref a group selecting *r* records (GROUP or GROUP@SOURCE), else
    the one worktree the selection narrowed it to, else the main checkout's
    branch, else the default branch."""
    for g in groups:
        for q, ref in sorted(r.refs.items()):
            if fnmatch.fnmatchcase(q if "@" in g else plain(q), g):
                return ref
    if r.focus is not None:
        _, picked = in_focus(r, list_worktrees(r))
        if len(picked) == 1:
            return picked[0].branch or picked[0].head or "HEAD"
    if r.workdir:
        head = git.out("symbolic-ref", "-q", "--short", "HEAD", cwd=r.workdir)
        return head or "HEAD"
    return r.default or "HEAD"


def resolve(r: Repo, ref: str) -> str | None:
    cwd = r.workdir or r.gitdir
    cands = [f"refs/heads/{ref}", f"refs/tags/{ref}"]
    if r.upstream:
        cands.append(f"refs/remotes/{r.upstream}/{ref}")
    cands.append(ref)
    for c in cands:
        sha = git.rev(c, cwd)
        if sha:
            return sha
    return None


def where(r: Repo, sha: str) -> tuple[str, str | None]:
    """('upstream'|'fork'|'local', fork branch) for a commit."""
    gd = r.gitdir
    if r.upstream and (git.lines("for-each-ref", "--contains", sha, "--format=%(refname)",
                                 f"refs/remotes/{r.upstream}", cwd=gd)
                       or git.lines("tag", "--contains", sha, cwd=gd)):
        return "upstream", None
    if r.fork:
        refs = git.lines("for-each-ref", "--contains", sha, "--format=%(refname:short)",
                         f"refs/remotes/{r.fork}", cwd=gd)
        refs = [x for x in refs if not x.endswith("/HEAD")]
        if refs:
            return "fork", refs[0].split("/", 1)[1]
    return "local", None


def save(repos: list[Repo], groups=()) -> tuple[str, list[str]]:
    """(lock file text, warnings)."""
    doc = tomlkit.document()
    doc.add(tomlkit.comment(f"mygits lock written {datetime.datetime.now().isoformat(timespec='seconds')}"))
    tab = tomlkit.table(is_super_table=True)
    warnings = []
    for r in repos:
        ref = _ref_for(r, groups)
        sha = resolve(r, ref)
        if not sha:
            warnings.append(f"{r.name}: cannot resolve {ref!r}; left out")
            continue
        on, fork_ref = where(r, sha)
        e = tomlkit.table()
        e["url"] = r.url("upstream") or str(r.gitdir)
        e["ref"] = ref
        e["commit"] = sha
        e["on"] = on
        if on == "fork":
            e["fork"] = r.url("fork")
            e["fork_ref"] = fork_ref
            warnings.append(f"{r.name}: {sha[:10]} is only on your fork ({fork_ref})")
        elif on == "local":
            warnings.append(f"{r.name}: {sha[:10]} is not on any remote; "
                            "the lock is not reproducible elsewhere")
        if r.workdir and git.out("status", "--porcelain", "-uno", cwd=r.workdir):
            e["dirty"] = True
            warnings.append(f"{r.name}: checkout has uncommitted changes not in the lock")
        tab[r.name] = e
    doc["repos"] = tab
    return tomlkit.dumps(doc), warnings


def load(path: Path) -> dict[str, dict]:
    return tomlkit.parse(path.read_text()).unwrap().get("repos", {})


def _match(entries: dict, repos: list[Repo]) -> dict[str, Repo | None]:
    out = {}
    for name, e in entries.items():
        r = next((r for r in repos if r.name == name), None)
        if r is None:
            r = next((r for r in repos if r.url("upstream")
                      and git.same_project(r.url("upstream"), e["url"])), None)
        out[name] = r
    return out


def check(entries: dict, repos: list[Repo]) -> list[tuple[str, str, str]]:
    """Rows of (name, status, detail).  Status is ok, moved, missing, unpublished."""
    rows = []
    for name, r in _match(entries, repos).items():
        e = entries[name]
        if r is None:
            rows.append((name, "missing", "no such repo here"))
            continue
        if not git.rev(e["commit"], r.gitdir):
            rows.append((name, "missing", f"commit {e['commit'][:10]} not in repo; fetch?"))
            continue
        cur = resolve(r, e["ref"])
        on, _ = where(r, e["commit"])
        if on == "local":
            rows.append((name, "unpublished", f"{e['commit'][:10]} is on no remote"))
        elif cur != e["commit"]:
            a = git.count(f"{e['commit']}..{cur}", r.gitdir) if cur else 0
            b = git.count(f"{cur}..{e['commit']}", r.gitdir) if cur else 0
            rows.append((name, "moved", f"{e['ref']} is now +{a}/-{b} from the lock"))
        else:
            rows.append((name, "ok", f"{e['ref']} @ {e['commit'][:10]} ({on})"))
    return rows


def restore(entries: dict, dest: Path, repos: list[Repo]) -> list[tuple[str, str]]:
    """Make DEST/NAME checkouts at each locked commit.  Rows of (name, result)."""
    rows = []
    dest.mkdir(parents=True, exist_ok=True)
    local = _match(entries, repos)
    for name, e in entries.items():
        target = dest / name
        sha = e["commit"]
        try:
            if (target / ".git").exists():
                if git.out("rev-parse", "HEAD", cwd=target) == sha:
                    rows.append((name, "already there"))
                    continue
                if git.out("status", "--porcelain", "-uno", cwd=target):
                    rows.append((name, "skipped: checkout has changes"))
                    continue
            else:
                args = ["clone", "--quiet", "--no-checkout"]
                ref = local.get(name)
                if ref is not None:
                    args += ["--reference-if-able", str(ref.gitdir), "--dissociate"]
                git.run(*args, e["url"], str(target))
            if not git.rev(sha, target):
                git.run("fetch", "--quiet", "origin", cwd=target, check=False)
            if not git.rev(sha, target) and e.get("fork"):
                git.run("fetch", "--quiet", e["fork"], e.get("fork_ref", sha), cwd=target)
            git.run("checkout", "--quiet", "--detach", sha, cwd=target)
            rows.append((name, f"at {sha[:10]}"))
        except git.GitError as err:
            rows.append((name, f"FAILED: {err}"))
    return rows
