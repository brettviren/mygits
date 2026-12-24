# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""What the shell can complete: repos, groups, branches, sources, forge hosts...

Each completer is the ``shell_complete`` of a parameter in the CLI.  They run
while a command line is being typed, so whatever goes wrong they say nothing,
and they find the repos without the git runs per repo that ``model.load``
needs to detect remote roles (or the ``gh`` run to learn who you are).
"""

from __future__ import annotations

import os
import socket
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from pathlib import Path

from click.shell_completion import CompletionItem

from . import config, forge, git, model, prcache, sources

LIMIT = 200


def completer(find):
    """Make a ``shell_complete`` of ``find(ctx, incomplete)``, giving (value, help) pairs."""

    @wraps(find)
    def shell_complete(ctx, param, incomplete):
        try:
            found = dict(find(ctx, incomplete))
        except Exception:       # a traceback would garble the command line being typed
            return []
        given = _given(ctx, param.name) if param.multiple or param.nargs == -1 else ()
        hits = [(v, h) for v, h in sorted(found.items())
                if v.startswith(incomplete) and v not in given
                and not any(c.isspace() for c in v)]        # which bash would split
        return [CompletionItem(v, help=h) for v, h in hits[:LIMIT]]

    return shell_complete


def _given(ctx, name) -> tuple:
    return tuple(ctx.params.get(name) or ())


def complete_file(ctx, param, incomplete):
    return [CompletionItem(incomplete, type="file")]


def complete_dir(ctx, param, incomplete):
    return [CompletionItem(incomplete, type="dir")]


# --- what there is ------------------------------------------------------------

def _config(ctx) -> config.Config:
    # Click does not run the top group, which makes the State, to complete.
    return config.Config(config.find(ctx.find_root().params.get("config_path")))


def _locate(p: Path) -> tuple[Path, Path | None] | None:
    """Like model._locate, but only reads files."""
    if not sources.is_repo_dir(p):
        return None
    gd = p / ".git"
    if gd.is_file():            # a linked worktree or a submodule
        gd = p / gd.read_text().removeprefix("gitdir:").strip()
        if (gd / "commondir").is_file():
            gd = gd / (gd / "commondir").read_text().strip()
    elif not gd.exists():
        gd = p
    gd = gd.resolve()
    return gd, (gd.parent if gd.name == ".git" else None)


def _repos(ctx) -> list[model.Repo]:
    """The repos mygits knows, by name and group, without their remotes."""
    cfg = _config(ctx)
    found = model.discover(cfg)
    return model.merge(cfg, found, [_locate(f.path) for f in found])


def _selected(ctx) -> list[model.Repo]:
    """The repos the command line selects so far, else all: the selection may
    be yet to come."""
    repos = _repos(ctx)
    # Click leaves the arguments in ctx.args when an option lacks its value.
    names = _given(ctx, "repos") + _given(ctx, "repo_opts") + tuple(ctx.args)
    groups, paths = _given(ctx, "groups"), _given(ctx, "paths")
    if ctx.params.get("everything"):
        return repos
    if not (names or groups or paths):
        paths = (os.getcwd(),)
    return model.select(repos, names, groups, paths=paths) or model.select(repos, everything=True)


def _refs(r: model.Repo, where: str, strip: int) -> list[str]:
    return git.lines("for-each-ref", f"--format=%(refname:lstrip={strip})", where, cwd=r.gitdir)


def _branches(r: model.Repo) -> list[str]:
    names = None
    if r.focus is not None:
        names, _ = model.in_focus(r, model.list_worktrees(r))
    return [b for b in _refs(r, "refs/heads", 2) if names is None or b in names]


def _one_repo(ctx) -> model.Repo:
    """The REPO of 'repos set'."""
    name = ctx.params.get("repo") or ctx.args[0]
    return model.select(_repos(ctx), (name,))[0]


def _some(names) -> str:
    """The name if there is one, else how many."""
    return next(iter(names)) if len(names) == 1 else f"{len(names)} repos"


# --- completers -----------------------------------------------------------------

def _repo_items(repos):
    return [(r.name, ",".join(sorted(r.groups)) or None) for r in repos]


def _group_items(repos, incomplete):
    """Groups, as GROUP@SOURCE once the '@' is typed."""
    members = defaultdict(set)
    for r in repos:
        for g in r.qgroups if "@" in incomplete else r.groups:
            members[g].add(r.name)
    return [(g, _some(names)) for g, names in members.items()]


@completer
def _complete_repo_name(ctx, incomplete):
    return _repo_items(_repos(ctx))


def complete_repo(ctx, param, incomplete):
    """Repo names, or the path of a repo."""
    names = _complete_repo_name(ctx, param, incomplete)     # some have a '/'
    if not names and ("/" in incomplete or incomplete.startswith((".", "~"))):
        return complete_dir(ctx, param, incomplete)
    return names


@completer
def complete_group(ctx, incomplete):
    return _group_items(_repos(ctx), incomplete)


@completer
def complete_repo_or_group(ctx, incomplete):
    repos = _repos(ctx)
    return [*_group_items(repos, incomplete), *_repo_items(repos)]


@completer
def complete_own_group(ctx, incomplete):
    """The groups you chose, as opposed to those a source makes."""
    cfg = _config(ctx)
    entries = [*cfg.sources, *cfg.repos.values()]
    return [(g, None) for g in {*cfg.groups, *(g for e in entries for g in config.source_groups(e))}]


@completer
def complete_source(ctx, incomplete):
    """Sources, which 'repos groups' takes."""
    cfg = _config(ctx)
    if not cfg.exists:
        return []
    return [*((e["name"], f"{e.get('type')} {e.get('path', '.')}") for e in cfg.named_sources()),
            (config.CONFIG_SCOPE, "[groups] and [repos.NAME]")]


@completer
def complete_branch(ctx, incomplete):
    """Local branches of the repos selected."""
    repos = _selected(ctx)
    where = defaultdict(set)
    with ThreadPoolExecutor(8) as ex:
        for r, names in zip(repos, ex.map(_branches, repos)):
            for b in names:
                where[b].add(r.name)
    return [(b, _some(names)) for b, names in where.items()]


@completer
def complete_remote(ctx, incomplete):
    r = _one_repo(ctx)
    # Of the URL only the project, as it may hold a password.
    return [(n, git.parse_url(git.config_get(f"remote.{n}.url", r.gitdir) or "").slug or None)
            for n in git.lines("remote", cwd=r.gitdir)]


@completer
def complete_default_branch(ctx, incomplete):
    """Branches on the repo's remotes."""
    return [(b, None) for b in _refs(_one_repo(ctx), "refs/remotes", 3) if b != "HEAD"]


@completer
def complete_cached_host(ctx, incomplete):
    """Forge hosts with a proposal cache."""
    return [(h, None) for h in prcache.cached_hosts()]


@completer
def complete_forge_host(ctx, incomplete):
    """Forge hosts, from the config, the caches and those everyone knows."""
    cfg = _config(ctx)
    hosts = {*forge.KNOWN, *(cfg.forge.get("hosts") or {}), *forge.registry(), *prcache.cached_hosts()}
    return [(h, kind) for h in hosts if (kind := forge.kind_of(h, cfg))]


@completer
def complete_source_host(ctx, incomplete):
    """This host, and the host globs in the config."""
    globs = {g for e in _config(ctx).sources for g in config.source_hosts(e) or ()}
    return [*((g, "in the config") for g in globs), (socket.gethostname(), "this host")]


@completer
def complete_howto(ctx, incomplete):
    from .cli import _howto_dir

    for p in _howto_dir().glob("*.md"):
        if p.name != "index.md":
            with p.open() as f:
                yield p.stem, f.readline().lstrip("# ").strip() or None
