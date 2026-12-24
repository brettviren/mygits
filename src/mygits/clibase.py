# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""Click plumbing: implicit help, full-width help text, sectioned command lists,
shared repo selection, plan/confirm/execute, and tables."""

from __future__ import annotations

import functools
import os
import shlex
import shutil
import sys

import click

from . import config as config_mod
from . import completers, git, model


def _width() -> int:
    return max(60, shutil.get_terminal_size((100, 24)).columns)


CONTEXT = dict(help_option_names=["-h", "--help"],
               terminal_width=_width(), max_content_width=_width())


class Command(click.Command):
    """A command that shows its help when given no arguments, unless *bare*."""

    def __init__(self, *args, bare: bool = False, **kw):
        kw.setdefault("context_settings", CONTEXT)
        super().__init__(*args, **kw)
        self.bare = bare

    def parse_args(self, ctx, args):
        if not args and not self.bare and not ctx.resilient_parsing:
            click.echo(ctx.get_help())
            ctx.exit(0)
        return super().parse_args(ctx, args)


class Group(click.Group):
    """Lists subcommands in definition order, optionally under section titles."""

    command_class = Command

    def __init__(self, *args, sections: dict[str, list[str]] | None = None, **kw):
        kw.setdefault("context_settings", CONTEXT)
        super().__init__(*args, **kw)
        self.sections = sections

    def list_commands(self, ctx):
        return list(self.commands)

    def parse_args(self, ctx, args):
        if not args and not ctx.resilient_parsing:   # ie, not in shell completion
            click.echo(ctx.get_help())
            ctx.exit(0)
        return super().parse_args(ctx, args)

    def format_commands(self, ctx, formatter):
        if not self.sections:
            return super().format_commands(ctx, formatter)
        names = self.list_commands(ctx)
        width = max(len(n) for n in names)
        limit = formatter.width - 6 - width
        for title, members in self.sections.items():
            rows = [(n.ljust(width), self.commands[n].get_short_help_str(limit))
                    for n in members if n in self.commands]
            if rows:
                with formatter.section(title):
                    formatter.write_dl(rows)


Group.group_class = Group


# --- context ----------------------------------------------------------------

class State:
    def __init__(self, config_path: str | None, jobs: int):
        self.config_path = config_path
        self.jobs = jobs
        self._cfg = None
        self._repos = None
        self.paths: tuple[str, ...] = ()     # -p PATH roots, set by @selection
        self.selector = ""                   # the last selection as arguments

    @property
    def cfg(self) -> config_mod.Config:
        if self._cfg is None:
            self._cfg = config_mod.Config(config_mod.find(self.config_path))
        return self._cfg

    @property
    def repos(self) -> list[model.Repo]:
        if self._repos is None:
            if not self.cfg.exists:
                click.secho("note: no mygits config; using repos under the current directory "
                            "(see 'mygits repos source -h')", fg="yellow", err=True)
            try:
                self._repos = model.load(self.cfg, jobs=self.jobs)
            except (OSError, ValueError) as e:
                raise click.ClickException(str(e))
        return self._repos

    def select(self, patterns=(), groups=(), everything=False, required=True):
        """The union of the repos named by *patterns*, *groups*, -p paths and
        -a.  With none of those, the repos under (or holding) the current
        directory."""
        paths = self.paths
        default = not (patterns or groups or paths or everything)
        if default:
            paths = (os.getcwd(),)
        chosen = model.select(self.repos, patterns, groups, everything, paths)
        self.selector = "-a" if everything else shlex.join(
            list(patterns) + [x for g in groups for x in ("-g", g)]
            + [x for p in paths for x in ("-p", "." if default else p)])
        for note in model.ambiguities(self.repos, patterns, groups):
            click.secho(f"note: {note}", fg="yellow", err=True)
        if not chosen and required:
            if default:
                raise click.ClickException(
                    "no repos under the current directory; select them with REPO, -r REPO, "
                    "-g GROUP, -p PATH or -a for all")
            raise click.ClickException("no repos match " + " ".join(
                list(patterns) + [f"-g {g}" for g in groups] + [f"-p {p}" for p in paths]))
        return chosen

    def analyze(self, repos):
        """Analyze branches, then lay the cached proposals over them."""
        from . import prcache
        out = model.analyze_all(repos, self.jobs)
        prcache.overlay(out, self.cfg)
        return out

    def sync_prs(self, repos, full=False, quiet=False):
        """Sync the proposal caches of the forges hosting *repos*' upstreams,
        then lay them over the (analyzed) repos again.  Warns of failures."""
        from . import prcache
        res = prcache.sync_hosts(prcache.upstream_hosts(repos), self.cfg,
                                 prcache.recorded_urls(repos), full, self.jobs)
        for s in res:
            if s.error:
                click.secho(f"warning: {s.host}: {s.error}", fg="yellow", err=True)
            for n in s.notes:
                click.secho(f"note: {s.host}: {n}", fg="yellow", err=True)
        prcache.overlay(repos, self.cfg)
        # Keep each branch's record in git config in step (where it may be written).
        for r in repos:
            for b in r.all_branches:
                if b.pr and b.pr_seen and (
                        git.config_get(f"branch.{b.name}.mygits-pr", r.gitdir) != b.pr
                        or git.config_get(f"branch.{b.name}.mygits-pr-state", r.gitdir)
                        != b.pr_state):
                    model.record_pr(r, b.name, b.pr, b.pr_state)
        return res


pass_state = click.make_pass_decorator(State)


def selection(f):
    """Options shared by commands that work on a set of repos.  The command
    gets repo_opts, groups and everything; -p paths go to State.paths."""
    inner = f

    @functools.wraps(inner)
    def wrapper(*args, paths=(), **kw):
        click.get_current_context().find_object(State).paths = tuple(paths)
        return inner(*args, **kw)
    f = wrapper
    f = click.option("-a", "--all", "everything", is_flag=True,
                     help="Select every repo mygits knows.")(f)
    f = click.option("-p", "--path", "paths", multiple=True, metavar="PATH",
                     type=click.Path(exists=True, file_okay=False),
                     help="Select the repos under PATH (checkout, git dir or a worktree), or "
                          "holding it; repeatable.")(f)
    f = click.option("-g", "--group", "groups", multiple=True, metavar="GROUP",
                     shell_complete=completers.complete_group,
                     help="Select the repos in GROUP (a glob, eg 'topic:*'), from any source, or "
                          "only those from source S with GROUP@S; repeatable.")(f)
    f = click.option("-r", "--repo", "repo_opts", multiple=True, metavar="REPO",
                     shell_complete=completers.complete_repo,
                     help="Select REPO (a name glob, or a path); repeatable.")(f)
    return f


def repo_args(f):
    return click.argument("repos", nargs=-1, metavar="[REPO]...",
                          shell_complete=completers.complete_repo)(f)


def plan_options(f):
    f = click.option("-y", "--yes", is_flag=True, help="Do it without asking.")(f)
    f = click.option("-n", "--dry-run", is_flag=True, help="Only show the plan.")(f)
    return f


# --- output -----------------------------------------------------------------

STATE_COLORS = {"local": "red", "unpushed": "yellow", "pushed": "cyan",
                "proposed": "blue", "closed": "magenta", "merged": "green",
                "absorbed": "green", "tracking": None, "clean": None}


def table(rows: list[list[str]], header: list[str] | None = None, styles=None) -> None:
    """Print aligned columns.  *styles* maps column index to a function of the
    cell text giving click.style kwargs."""
    if not rows:
        return
    allrows = ([header] if header else []) + rows
    widths = [max(len(str(r[i])) for r in allrows) for i in range(len(allrows[0]))]
    if header:
        click.secho("  ".join(h.ljust(w) for h, w in zip(header, widths)).rstrip(), bold=True)
    for row in rows:
        cells = []
        for i, (c, w) in enumerate(zip(row, widths)):
            txt = str(c).ljust(w) if i < len(row) - 1 else str(c)
            style = styles[i](str(c)) if styles and i in styles else None
            if style:
                txt = click.style(txt, **style)
            cells.append(txt)
        click.echo("  ".join(cells).rstrip())


def run_plan(steps, dry_run: bool, yes: bool, verb: str) -> None:
    todo = [s for s in steps if s.do]
    skipped = [s for s in steps if not s.do]
    if todo:
        table([[s.repo.name, s.branch or "", s.what] for s in todo], ["REPO", "BRANCH", "PLAN"])
    if skipped:
        click.echo()
        click.secho("Skipped:", bold=True)
        table([[s.repo.name, s.branch or "", s.skip] for s in skipped])
    if not todo:
        click.echo(f"Nothing to {verb}.")
        return
    if dry_run:
        return
    if not yes:
        click.echo()
        click.confirm(f"{verb.capitalize()} {len(todo)} branch(es)?", abort=True)
    failed = 0
    for s in todo:
        label = f"{s.repo.name} {s.branch or ''}".strip()
        try:
            msg = s.do()
            click.echo(f"{click.style('ok', fg='green')}    {label}: {msg}")
        except Exception as e:      # report and carry on with the others
            failed += 1
            click.echo(f"{click.style('FAIL', fg='red')}  {label}: {e}")
    if failed:
        sys.exit(1)
