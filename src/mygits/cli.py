# SPDX-FileCopyrightText: 2026 Brookhaven Science Associates, LLC.
# SPDX-License-Identifier: Apache-2.0

"""The mygits command line."""

from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import click

from . import actions, completers, config, dev, forge, git, lock, model, sources
from .clibase import (Group, State, pass_state, plan_options, repo_args, run_plan,
                      selection, table, STATE_COLORS)
from .completions import add_completions


def _sel(state, repos, repo_opts, groups, everything, required=True):
    return state.select(tuple(repos) + tuple(repo_opts), groups, everything, required)


@click.group(cls=Group, sections={
    "Look": ["status", "fetch", "prs"],
    "Act": ["propose", "land", "sweep", "run"],
    "Record": ["lock"],
    "Setup and less common": ["dev", "repos", "expert", "completions"],
    "Help": ["howto"],
})
@click.option("--config", "config_path", metavar="FILE", envvar="MYGITS_CONFIG",
              shell_complete=completers.complete_file,
              help="Config file (default: nearest mygits.toml, else "
                   "~/.config/mygits/config.toml).")
@click.option("-j", "--jobs", default=8, show_default=True,
              help="Repos to work on in parallel.")
@click.version_option(package_name="mygits", message="%(version)s")
@click.pass_context
def cli(ctx, config_path, jobs):
    """Track your work across many git repos and move it upstream.

    mygits looks after a set of repos (see 'mygits repos') and every local branch in them that
    holds commits upstream does not have.  In each repo the 'upstream' remote is the canonical
    project and the 'fork' remote is your copy of it.  Each repo has a policy for how work
    reaches upstream's default branch: 'land' (push it there with 'mygits land') or 'propose'
    (a pull request with 'mygits propose').  The policy is 'land' for repos you own (your
    account or an org you list) and 'propose' for others, unless the config sets it per org or
    per repo; --override-policy makes a one-off exception.

    \b
    Each branch has a state:
      local     commits exist only here        proposed  a pull request is open
      unpushed  newer commits than its remote  merged    its pull request was merged
      pushed    on a remote, no PR yet         absorbed  upstream has all its changes
      tracking  a copy of someone else's upstream branch, not your work

    Start with 'mygits status'.  It lists your work and names the command that moves each piece
    forward.  Commands that work on many repos take the union of: REPO name globs (or -r REPO),
    -g GROUP, -p PATH (repos under PATH) and -a (all).  With none of these they take the repos
    under the current directory, or the one holding it; a path into a linked worktree, or a
    xero topic's group, narrows a repo to that worktree's branch.  Commands that change things show
    a plan and ask first: -n only shows the plan and -y skips the question.  'mygits howto'
    lists the guides.
    """
    ctx.obj = State(config_path, jobs)


# --- Look -------------------------------------------------------------------

def _hints(repos, ignore=(), selector="-a") -> list[str]:
    """Commands that move the work in *repos* on.  They name the repos, or
    when there are many or the selection narrowed a repo to some of its
    worktrees, repeat the *selector* that chose them."""
    land, propose, sweep, branch_off, switch = defaultdict(list), [], [], [], []
    detached = [w.path for r in repos for w in r.detached if w.state == "detached"]
    for r in repos:
        for b in r.branches:
            if any(fnmatch.fnmatch(b.name, g) for g in ignore):
                continue
            if b.state in model.DONE and not b.is_default:
                users = r.users(b.worktree)
                for u in users:      # a xero topic still links to it
                    topic = model.plain(u).removeprefix("topic:")
                    switch.append(f"xero source switch -t {topic} {model.plain(r.name)} "
                                  f"{r.default or 'REF'}")
                if not users:
                    sweep.append(r.name)
            elif b.state in ("local", "unpushed", "pushed") and b.ahead:
                if r.policy == "land":
                    land[b.name].append(r.name)
                elif b.is_default:
                    branch_off.append(r.name)
                else:
                    propose.append(r.name)

    focused = {r.name for r in repos if r.focus is not None}

    def names(lst):
        lst = sorted(set(lst))
        return " ".join(lst) if len(lst) <= 4 and not focused & set(lst) else selector

    out = []
    if propose:
        out.append(f"propose fixes as pull requests:  mygits propose {names(propose)}")
    for br, rs in sorted(land.items()):
        out.append(f"land '{br}' on upstream:  mygits land -b {br} {names(rs)}")
    if sweep:
        out.append(f"delete branches upstream has:  mygits sweep {names(sweep)}")
    for cmd in sorted(set(switch)):
        out.append(f"move a topic off a finished branch (or to a release):  {cmd}")
    if branch_off:
        out.append(f"move commits off a default branch:  mygits expert branch-off NEW "
                   f"{names(branch_off)}")
    for p in detached:
        out.append(f"keep detached work on a branch:  git -C {p} switch -c NEW")
    return out


@cli.command(bare=True)
@repo_args
@selection
@click.option("-s", "--state", "states", multiple=True, type=click.Choice(list(model.STATES)),
              help="Show only branches in STATE; repeatable.")
@click.option("--policy", "kind", type=click.Choice(["land", "propose"]),
              help="Show only repos whose policy is land, or propose.")
@click.option("-l", "--long", "long_", is_flag=True,
              help="Also show clean default branches, tracking branches and repos with no work.")
@click.option("--fetch", is_flag=True, help="Fetch upstream and fork remotes first.")
@click.option("--prs", is_flag=True,
              help="Sync the cache of your pull/merge requests from the forges first.")
@click.option("--json", "as_json", is_flag=True, help="Print JSON instead of a table.")
@pass_state
def status(state, repos, repo_opts, groups, everything, states, kind, long_, fetch, prs,
           as_json):
    """Show branches holding work that upstream does not have yet.

    With no arguments, looks at the repos under the current directory (or the one holding it).
    Each row is one local branch, or a worktree detached at a commit (shown as '(SHA)'): its
    repo and that repo's policy (land or propose), its state, how many commits it is ahead of
    and behind upstream's default branch, where it was pushed, the repo's groups, and notes
    (uncommitted changes, pull request URL, a detached worktree's path).  Where the selection
    names only some worktrees of a repo (-p into a linked worktree, or a xero topic's group),
    only their branches are shown.  Repo problems such as a missing upstream branch follow,
    then hints naming the command that moves each kind of work forward.  States are judged
    from what was last
    fetched, so use --fetch (or 'mygits fetch') to see the latest.
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    if kind:
        sel = [r for r in sel if r.kind == kind]
    if fetch:
        _fetch(state, sel, False, quiet=True)
        state._repos = None
        focus = {s.gitdir: s.focus for s in sel}
        sel = [r for r in state.repos if r.gitdir in focus]
        for r in sel:
            r.focus = focus[r.gitdir]
    state.analyze(sel)
    if prs:
        state.sync_prs(sel)

    def shown(r, b):
        if states:
            return b.state in states
        if long_:
            return True
        return b.state not in ("clean", "tracking") or b.dirty

    if as_json:
        click.echo(json.dumps([r.to_dict() for r in sel], indent=1, default=str))
        return
    def groups(r):
        return ",".join(sorted(r.groups)) or "-"

    rows = []
    for r in sel:
        bs = [b for b in r.branches if shown(r, b)]
        ds = [w for w in r.detached if shown(r, w)]
        if not bs and not ds and long_ and not states:
            rows.append([r.name, r.kind, "", "", "", "", groups(r),
                         "no branches" if r.focus is None else "none selected"])
        for b in bs:
            notes = []
            if b.dirty:
                notes.append("dirty")
            if b.pr:
                notes.append(b.pr + (f" [{b.pr_note}]" if b.pr_note else ""))
            rows.append([r.name, r.kind, b.name, b.state, f"+{b.ahead}/-{b.behind}",
                         b.push_ref or "-", groups(r), " ".join(notes)])
        for w in ds:
            rows.append([r.name, r.kind, f"({(w.head or '')[:7]})", w.state,
                         f"+{w.ahead}/-{w.behind}", "-", groups(r),
                         " ".join(["dirty"] * w.dirty + [w.path])])
    table(rows, ["REPO", "POLICY", "BRANCH", "STATE", "+/-", "PUSHED TO", "GROUPS", "NOTES"],
          styles={3: lambda s: {"fg": STATE_COLORS.get(s)},
                  7: lambda s: {"fg": "red"} if "dirty" in s else None})
    if not rows:
        click.echo(f"No work outside upstream in {len(sel)} repos.")
    probs = defaultdict(list)
    for r in sel:
        for p in r.problems:
            probs[p].append(r.name)
    if probs:
        click.echo()
        click.secho("Problems:", bold=True)
        rows = []
        for p, names in probs.items():
            who = names[0] if len(names) == 1 else (
                f"{len(names)} repos ({', '.join(names[:3])}{', ...' if len(names) > 3 else ''})")
            rows.append([who, p])
        table(rows)
    hints = _hints(sel, state.cfg.ignore_branches, state.selector)
    if hints:
        click.echo()
        click.secho("Next:", bold=True)
        for h in hints:
            click.echo("  " + h)


def _try(fn, *args):
    try:
        fn(*args)
    except (forge.ForgeError, git.GitError) as e:
        return f"{args[0].name}: {e}"
    return None


def _fetch(state, sel, all_remotes, quiet=False):
    def one(r):
        try:
            return r, actions.fetch(r, all_remotes), None
        except git.GitError as e:
            return r, None, e
    failed = 0
    with ThreadPoolExecutor(state.jobs) as ex:
        for r, msg, err in ex.map(one, sel):
            if err:
                failed += 1
                click.secho(f"FAIL  {r.name}: {err}", fg="red", err=True)
            elif not quiet:
                click.echo(f"ok    {r.name}: {msg}")
    return failed


@cli.command()
@repo_args
@selection
@click.option("--all-remotes", is_flag=True, help="Fetch every remote, not just upstream and fork.")
@click.option("--prs", is_flag=True, help="Also sync the cache of your pull/merge requests.")
@pass_state
def fetch(state, repos, repo_opts, groups, everything, all_remotes, prs):
    """Fetch the upstream and fork remotes of the selected repos, in parallel.

    Prunes deleted remote branches and records upstream's default branch when it is not yet
    known.  Fetching changes no local branch, so it is always safe; do it before judging what
    is absorbed or behind.

    \b
    Examples:
      mygits fetch -a
      mygits fetch -g 'topic:*'
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    failed = _fetch(state, sel, all_remotes)
    if prs:
        for s in state.sync_prs(sel):
            if not s.error:
                click.echo(f"ok    {s.host}: {actions.n_(s.fetched, 'proposal')}"
                           f"{' (full sync)' if s.full else ' updated'}")
    if failed:
        sys.exit(1)


# --- prs ----------------------------------------------------------------------

@cli.group(name="prs")
def prs_group():
    """Your pull requests (GitHub, Gitea, Forgejo) and merge requests (GitLab), cached.

    mygits keeps a cache per forge host of the proposals you opened, under
    ~/.cache/mygits/forges.  'status', 'propose' and 'sweep' read it without the network;
    'prs sync -a' (or --prs on those commands, or 'fetch --prs') brings it up to date, asking
    each host only for what changed since the last sync.  See 'mygits howto
    track-proposals-across-forges'.
    """


def _prs_rows(cfg, repos, which, host_glob):
    from . import prcache
    local = {}
    for r in repos:
        for b in r.all_branches:
            if b.pr:
                local[b.pr] = f"{r.name} {b.name}"
    rows = []
    for host in prcache.cached_hosts():
        if host_glob and not fnmatch.fnmatchcase(host, host_glob):
            continue
        c = prcache.HostCache(host)
        for p in sorted(c.proposals.values(), key=lambda p: p.updated, reverse=True):
            if which != "all" and p.state != which.upper():
                continue
            rows.append((p, local.get(p.url)))
    return rows


@prs_group.command(name="list", bare=True)
@click.option("-s", "--state", "which", default="open", show_default=True,
              type=click.Choice(["open", "merged", "closed", "all"]),
              help="Which proposals to list.")
@click.option("--host", metavar="GLOB", shell_complete=completers.complete_cached_host,
              help="Only proposals on hosts matching GLOB.")
@click.option("--json", "as_json", is_flag=True, help="Print JSON instead of a table.")
@pass_state
def prs_list(state, which, host, as_json):
    """List the cached proposals, newest first, with the local branch of each (if known).

    Reads only the cache; 'mygits prs sync -a' first to see the latest.  A proposal with no local
    branch ('-') is work you may have deleted locally, or made elsewhere.
    """
    repos = state.analyze(list(state.repos))
    rows = _prs_rows(state.cfg, repos, which, host)
    if as_json:
        click.echo(json.dumps([dict(p.to_dict(), local=loc) for p, loc in rows], indent=1))
        return
    if not rows:
        click.echo(f"No {'' if which == 'all' else which + ' '}proposals cached; "
                   "'mygits prs sync -a' fetches them.")
        return
    from .prcache import age, ago
    table([[p.state.lower() + (" draft" if p.draft else ""), f"{p.host}/{p.base}#{p.number}",
             p.head_branch, loc or "-", ago(age(p.updated)), p.title[:60]] for p, loc in rows],
          ["STATE", "PROPOSAL", "BRANCH", "LOCAL", "UPDATED", "TITLE"])


@prs_group.command(name="sync")
@click.argument("hosts", nargs=-1, metavar="[HOST]...",
                shell_complete=completers.complete_forge_host)
@click.option("-a", "--all", "everything", is_flag=True,
              help="Every host: those of all known repos' upstreams and those cached.")
@click.option("--full", is_flag=True, help="Fetch every proposal again, not just changes.")
@pass_state
def prs_sync(state, hosts, everything, full):
    """Bring the proposal caches of HOSTs (or -a: all) up to date from the forges.

    Asks each host for your proposals changed since its last sync, and for any proposal a
    branch records in git config.  Hosts not known as forges are asked once which forge they
    run.  'status --prs' and 'fetch --prs' sync just the hosts of the repos they select.

    \b
    Examples:
      mygits prs sync -a
      mygits prs sync --full gitlab.cern.ch
    """
    from . import prcache
    repos = state.repos
    todo = set(hosts) | (prcache.upstream_hosts(repos) | set(prcache.cached_hosts())
                         if everything else set())
    res = prcache.sync_hosts(todo, state.cfg, prcache.recorded_urls(repos), full, state.jobs)
    if not res:
        click.echo("No forge hosts to sync.")
    failed = 0
    for s in res:
        for n in s.notes:
            click.secho(f"note: {s.host}: {n}", fg="yellow", err=True)
        if s.error:
            failed += 1
            click.echo(f"{click.style('FAIL', fg='red')}  {s.host}: {s.error}")
        else:
            click.echo(f"{click.style('ok', fg='green')}    {s.host} ({s.kind}): "
                       f"{actions.n_(s.fetched, 'proposal')}{' (full sync)' if s.full else ' updated'}")
    if failed:
        sys.exit(1)


@prs_group.command(name="check", bare=True)
@pass_state
def prs_check(state):
    """Check the proposal caches against each other, git and the clock, without the network.

    Lists each host's cache (kind, your login, last sync, counts) and reports: branches whose
    recorded proposal is not cached, cached proposals that may be stale (an open one whose
    head differs from the pushed branch, or not seen within its lifetime), open proposals with
    no local branch, and proposals on projects mygits does not know.
    """
    from . import forge as forge_mod, prcache
    hosts = prcache.cached_hosts()
    repos = state.analyze(list(state.repos))
    ups = {(git.parse_url(r.url("upstream")).host, git.parse_url(r.url("upstream")).path.lower())
           for r in repos if r.url("upstream")}
    rows = []
    for h in hosts:
        c = prcache.HostCache(h)
        n = defaultdict(int)
        for p in c.proposals.values():
            n[p.state] += 1
        rows.append([h, c.data.get("kind") or "?", c.data.get("login") or "?",
                     prcache.ago(prcache.age(c.data.get("synced"))) + " ago",
                     str(n["OPEN"]), str(n["MERGED"]), str(n["CLOSED"]), c.note])
    if rows:
        table(rows, ["HOST", "KIND", "LOGIN", "SYNCED", "OPEN", "MERGED", "CLOSED", ""])
    else:
        click.echo("No proposal caches yet; 'mygits prs sync -a' makes them.")
    issues = []
    seen = set()
    for r in repos:
        up = git.parse_url(r.url("upstream") or "")
        for b in r.all_branches:
            if not b.pr:
                continue
            seen.add(b.pr)
            if not b.pr_seen:
                if forge_mod.kind_of(up.host, state.cfg):
                    issues.append([r.name, b.name, f"{b.pr} is recorded but not cached"])
            elif b.pr_note:
                issues.append([r.name, b.name, f"{b.pr} may be stale: {b.pr_note}"])
    for h in hosts:
        for p in prcache.HostCache(h).proposals.values():
            if p.state != "OPEN" or p.url in seen:
                continue
            if (h, p.base.lower()) not in ups:
                issues.append(["-", p.head_branch, f"{p.url} is on a project mygits does not know"])
            else:
                issues.append(["-", p.head_branch, f"{p.url} is open with no local branch"])
    if issues:
        click.echo()
        click.secho("Findings:", bold=True)
        table(issues)
    reg = forge_mod.registry()
    others = sorted(h for h, v in reg.items() if v.get("kind") == "none")
    if others:
        click.echo()
        click.echo("Hosts that are not forges (asked again after a week): " + ", ".join(others))


@prs_group.command(name="clear")
@click.argument("hosts", nargs=-1, metavar="[HOST]...",
                shell_complete=completers.complete_cached_host)
@click.option("--all", "everything", is_flag=True,
              help="Clear every host's cache and what mygits learned about hosts.")
def prs_clear(hosts, everything):
    """Delete the proposal cache of HOSTs (or --all); the next sync fetches everything again."""
    from . import forge as forge_mod, prcache
    if not hosts and not everything:
        raise click.UsageError("name a HOST, or give --all")
    for h in (prcache.cached_hosts() if everything else hosts):
        for suffix in (".json", ".lock"):
            prcache._file(h, suffix).unlink(missing_ok=True)
        click.echo(f"cleared {h}")
    if everything:
        (forge_mod.cache_dir() / "hosts.json").unlink(missing_ok=True)


# --- Act --------------------------------------------------------------------

def _branch_opt(required=False, help_=None):
    return click.option("-b", "--branch", "branches", multiple=True, metavar="GLOB",
                        required=required, shell_complete=completers.complete_branch,
                        help=help_ or "Only branches matching GLOB; repeatable.")


@cli.command()
@repo_args
@selection
@_branch_opt()
@click.option("--draft", is_flag=True, help="Open pull requests as drafts.")
@click.option("--title", help="PR title (default: the commit subject, or the branch name).")
@click.option("--body", help="PR body (default: the commit message, or a list of commits).")
@click.option("--force", is_flag=True,
              help="Force-push (with lease) to the fork, eg after a rebase.")
@click.option("--reopen", is_flag=True, help="Propose branches whose last PR was closed.")
@click.option("--override-policy", is_flag=True,
              help="Also propose in repos whose policy is land (a one-off: get a review).")
@plan_options
@pass_state
def propose(state, repos, repo_opts, groups, everything, branches, draft, title, body, force,
            reopen, override_policy, dry_run, yes):
    """Open pull requests for your fixes in repos whose policy is propose.

    For each selected branch with work upstream lacks: pushes it to upstream if you may push
    there, else to your fork (making the fork on the forge, as remote 'fork', if you have
    none), and opens a pull request (a merge request on GitLab) against upstream's default
    branch, titled from the commit (or branch name) and described by the commit messages.
    Works with GitHub (through 'gh'), GitLab and Gitea/Forgejo (see 'mygits prs').  The URL is
    kept in git config and the proposal in mygits' cache, so 'mygits status' shows it.  A
    branch with an open proposal just gets its new commits pushed.  Upstreams on no known
    forge get 'git format-patch' files instead, written under ~/.cache/mygits/patches.  Repos
    whose policy is land are skipped (use 'mygits land') unless --override-policy.

    \b
    Examples:
      mygits propose -n -a          # see what would be proposed
      mygits propose -g topic:foo   # the work of one xero topic
      mygits propose -b fix-x proj  # one branch
      mygits propose --override-policy -b risky wire-cell-spack
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    want = lambda r: r.policy == "propose" or override_policy
    sel = [r for r in sel if want(r)] + [r for r in sel if not want(r)]
    state.analyze(sel)
    state.sync_prs([r for r in sel if want(r)])
    opts = dict(draft=draft, title=title, body=body, force=force, reopen=reopen,
                override_policy=override_policy)
    steps = [s for r in sel for s in actions.plan_propose(r, branches, state.cfg, opts)]
    run_plan(steps, dry_run, yes, "propose")


@cli.command()
@repo_args
@selection
@_branch_opt(required=True,
             help_="The branches to land (a name or glob); repeatable.")
@click.option("--override-policy", is_flag=True,
              help="Also land in repos whose policy is propose (a one-off: skip the PR).")
@plan_options
@pass_state
def land(state, repos, repo_opts, groups, everything, branches, override_policy, dry_run, yes):
    """Push finished branches onto upstream's default branch in repos whose policy is land.

    For each selected repo with a matching branch: fast-forwards upstream's default branch
    to it when possible, else pushes a merge commit (made without touching any checkout).
    Branches that would conflict are skipped.  The local default branch follows if it can be
    fast-forwarded cleanly.  The landed branch stays; 'mygits sweep' deletes it later.
    Repos whose policy is propose are skipped (use 'mygits propose') unless --override-policy,
    which needs push access to upstream.

    \b
    Examples:
      mygits land -b phlex-0.4 -a   # in every repo that has it and lands
      mygits land --override-policy -b typo wire-cell-python   # one-off direct push
      mygits land -b main tool      # push commits made directly on main
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    state.analyze(sel)
    steps = [s for r in sel for s in actions.plan_land(r, branches, override_policy)]
    run_plan(steps, dry_run, yes, "land")


@cli.command()
@repo_args
@selection
@_branch_opt()
@click.option("--worktrees", is_flag=True,
              help="Also remove clean worktrees that have such a branch checked out.")
@click.option("--local-only", is_flag=True,
              help="Keep the pushed copies on your fork (or owned upstream).")
@click.option("--fetch", is_flag=True, help="Fetch first, to see what upstream absorbed lately.")
@click.option("--prs", is_flag=True,
              help="Sync the cache of your pull/merge requests first, to see which were merged.")
@plan_options
@pass_state
def sweep(state, repos, repo_opts, groups, everything, branches, worktrees, local_only, fetch,
          prs, dry_run, yes):
    """Delete branches whose work upstream already has.

    A branch is done when upstream's default branch contains its commits, or the same changes
    (after a rebase, cherry-pick or squash merge), or when its pull request was merged.  For
    each such branch: deletes it locally and deletes its pushed copy on your fork (or on an
    owned upstream; never on someone else's).  A branch checked out in a worktree is skipped
    unless --worktrees, which removes that worktree when it is clean.  Default branches are
    never touched.

    \b
    Examples:
      mygits sweep -n --fetch -a
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    if fetch:
        _fetch(state, sel, False, quiet=True)
    state.analyze(sel)
    if prs:
        state.sync_prs(sel)
    opts = dict(worktrees=worktrees, local_only=local_only)
    steps = [s for r in sel for s in actions.plan_sweep(r, branches, opts)]
    run_plan(steps, dry_run, yes, "sweep")


@cli.command(context_settings=dict(ignore_unknown_options=True,
                                   allow_interspersed_args=False))
@selection
@click.option("-q", "--quiet", is_flag=True, help="Do not show repos whose command printed nothing.")
@click.argument("command", nargs=-1, required=True, type=click.UNPROCESSED)
@pass_state
def run(state, repo_opts, groups, everything, quiet, command):
    """Run a command in each selected repo, like myrepos' 'mr run'.

    Repos are selected with -r, -g or -a, given before the command.  The command runs in the
    repo's checkout (or bare git dir) with MYGITS_REPO, MYGITS_UPSTREAM, MYGITS_FORK,
    MYGITS_DEFAULT and MYGITS_BASE set.  A single argument is run by the shell, so it may use
    pipes and those variables.  Output is shown per repo; the exit code is 1 if any failed.

    \b
    Examples:
      mygits run -a git status -s
      mygits run -q -g 'topic:*' 'git log --oneline $MYGITS_BASE..HEAD'
    """
    sel = _sel(state, (), repo_opts, groups, everything)

    def one(r):
        env = dict(os.environ, MYGITS_REPO=r.name, MYGITS_UPSTREAM=r.upstream or "",
                   MYGITS_FORK=r.fork or "", MYGITS_DEFAULT=r.default or "",
                   MYGITS_BASE=r.base or "")
        cmd = command[0] if len(command) == 1 else list(command)
        cp = subprocess.run(cmd, shell=len(command) == 1, cwd=r.path, env=env,
                            capture_output=True, text=True)
        return r, cp

    failed = 0
    with ThreadPoolExecutor(state.jobs) as ex:
        for r, cp in ex.map(one, sel):
            text = (cp.stdout + cp.stderr).rstrip()
            if cp.returncode:
                failed += 1
            if quiet and not text and not cp.returncode:
                continue
            mark = click.style(f" (exit {cp.returncode})", fg="red") if cp.returncode else ""
            click.secho(f"== {r.name}", bold=True, nl=False)
            click.echo(mark)
            if text:
                click.echo(text)
    if failed:
        sys.exit(1)


# --- Record -----------------------------------------------------------------

@cli.group(name="lock")
def lock_grp():
    """Record or reproduce the exact commits of a set of repos (an ecosystem release).

    A lock file lists, per repo, the upstream URL, a ref and its commit, and whether that commit
    can be fetched from upstream, only from your fork, or only from this machine.  Commit it
    and tag it, next to your spack.yaml or similar, to mark a release of many repos.
    """


@lock_grp.command(name="save")
@repo_args
@selection
@click.option("-o", "--output", type=click.Path(dir_okay=False), help="Write here, not stdout.")
@pass_state
def lock_save(state, repos, repo_opts, groups, everything, output):
    """Write a lock file with the current commit of each selected repo.

    The ref locked is: for a repo selected by a group that records refs (a xero topic,
    -g topic:NAME), that topic's ref; for a checkout, its current branch; for a bare repo, the
    default branch.  Warns about commits that are only on your fork or on no remote at all.
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    text, warnings = lock.save(sel, groups)
    if output:
        Path(output).write_text(text)
        click.echo(f"wrote {output} ({len(sel)} repos)")
    else:
        click.echo(text, nl=False)
    for w in warnings:
        click.secho(f"warning: {w}", fg="yellow", err=True)


@lock_grp.command(name="check")
@click.argument("lockfile", type=click.Path(exists=True, dir_okay=False))
@pass_state
def lock_check(state, lockfile):
    """Compare a lock file with the repos here.

    For each locked repo, says whether its ref still points at the locked commit, has moved
    (and by how much), or is missing, and flags commits on no remote.  Exits 1 unless all are
    ok.
    """
    rows = lock.check(lock.load(Path(lockfile)), state.repos)
    table([list(r) for r in rows], ["REPO", "STATUS", "DETAIL"],
          styles={1: lambda s: {"fg": "green" if s == "ok" else "red"}})
    if any(r[1] != "ok" for r in rows):
        sys.exit(1)


@lock_grp.command(name="restore")
@click.argument("lockfile", type=click.Path(exists=True, dir_okay=False))
@click.argument("directory", type=click.Path(file_okay=False))
@pass_state
def lock_restore(state, lockfile, directory):
    """Make a checkout of every locked repo at its locked commit, under DIRECTORY.

    Clones DIRECTORY/NAME from the upstream URL (borrowing objects from a matching local repo
    when there is one, for speed), fetches from the fork when the commit is only there, and
    checks the commit out detached.  Existing clean checkouts are moved to the commit; ones
    with changes are skipped.  Your own repos are not touched.
    """
    rows = lock.restore(lock.load(Path(lockfile)), Path(directory), state.repos)
    table([list(r) for r in rows], ["REPO", "RESULT"])
    if any(r[1].startswith("FAILED") for r in rows):
        sys.exit(1)


# --- Setup ------------------------------------------------------------------

@cli.group()
def repos():
    """Choose which repos mygits manages, see their remote roles, and fix them.

    Repos come from sources in the config file: directories to scan, a myrepos .mrconfig, xero
    areas and Spack environments, plus single repos.  Each repo joins groups: from its source
    (xero gives 'xero', 'spack' and 'topic:NAME'), from the source's 'groups' setting and from
    [groups] name globs in the config.  Every source has a name.  A group a source makes belongs
    to it (GROUP@SOURCE), and groups you choose belong to 'config'; plain GROUP means all of
    them (two xero areas both give 'spack').  Repo names that clash are shown as NAME@SOURCE.  Start with
    'mygits repos source' and check the result with 'mygits repos list'.
    """


@repos.command(name="list", bare=True)
@repo_args
@selection
@click.option("-q", "--qualified", is_flag=True, help="Show groups as GROUP@SOURCE.")
@click.option("--json", "as_json", is_flag=True, help="Print JSON instead of a table.")
@pass_state
def repos_list(state, repos, repo_opts, groups, everything, qualified, as_json):
    """List repos with their policy, upstream, fork, default branch and groups.

    With no arguments, lists those under the current directory (or the one holding it).
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    if as_json:
        click.echo(json.dumps([r.to_dict() for r in sel], indent=1, default=str))
        return

    def slug(r, role):
        u = r.url(role)
        return git.parse_url(u).slug if u else "-"

    table([[r.name, r.policy, f"{r.upstream or '-'}:{slug(r, 'upstream')}",
            f"{r.fork}:{slug(r, 'fork')}" if r.fork else "-", r.default or "?",
            ",".join(r.qgroups if qualified else sorted(r.groups))] for r in sel],
          ["REPO", "POLICY", "UPSTREAM", "FORK", "DEFAULT", "GROUPS"])


@repos.command(name="show")
@click.argument("names", nargs=-1, metavar="[REPO|GROUP]...",
                shell_complete=completers.complete_repo_or_group)
@selection
@pass_state
def repos_show(state, names, repo_opts, groups, everything):
    """Show everything mygits knows about repos: paths, roles, sources, groups, worktrees and
    branches.  Where the selection narrows a repo to some worktrees, only their branches are
    listed and the worktrees selected are marked '*'.

    Each argument is a repo name glob, or a path, or failing those a group (GROUP or
    GROUP@SOURCE).
    """
    pats, grps = list(repo_opts), list(groups)
    for n in names:
        (pats if model.select(state.repos, (n,)) else grps).append(n)
    sel = state.select(tuple(pats), tuple(grps), everything)
    for r in state.analyze(sel):
        click.secho(r.name, bold=True)
        rows = [["git dir", str(r.gitdir)], ["checkout", str(r.workdir or "(bare)")],
                ["policy", f"{r.policy} (from {r.policy_from})"],
                ["owned", "yes: you may push upstream" if r.owned else "no"],
                ["default", r.default or "?"],
                ["base", r.base or "?"], ["groups", ", ".join(r.qgroups)],
                ["sources", ", ".join(f"{n} ({src})" for n, src in zip(r.scopes, r.sources))]]
        for n, u in r.remotes.items():
            role = "upstream" if n == r.upstream else "fork" if n == r.fork else ""
            rows.append([f"remote {n}", f"{u} {role}".strip()])
        for p in r.problems:
            rows.append(["problem", p])
        if r.focus is not None:
            rows.append(["selected", f"{actions.n_(len(r.branches), 'branch')} of "
                                     f"{len(r.all_branches)}"])
        table(rows)
        _, picked = model.in_focus(r, r.worktrees)
        if r.worktrees:
            click.echo()
            table([["*" if r.focus is not None and w in picked else "", w.path,
                    w.branch or f"({(w.head or '')[:7]} detached)",
                    "main" if w.main else "linked"] for w in r.worktrees],
                  ["", "WORKTREE", "ON", "KIND"])
        click.echo()
        table([[b.name, b.state, f"+{b.ahead}/-{b.behind}", b.push_ref or "-",
                b.worktree or "", b.pr or ""] for b in r.branches],
              ["BRANCH", "STATE", "+/-", "PUSHED TO", "WORKTREE", "PR"],
              styles={1: lambda s: {"fg": STATE_COLORS.get(s)}})


@repos.command(name="groups", bare=True)
@click.option("-q", "--qualified", is_flag=True,
              help="One row per GROUP@SOURCE instead of merging same-named groups.")
@click.option("-s", "--source", "only", metavar="SOURCE",
              shell_complete=completers.complete_source,
              help="Only the groups made by source SOURCE (a glob).")
@pass_state
def repos_groups(state, qualified, only):
    """List the groups, which sources made them and the repos in each.

    Groups of one name from several sources (eg 'spack' from two xero areas and from your own
    [groups]) are merged here and when selecting with -g GROUP; the SOURCES column shows them
    in yellow.  -q lists them apart, and -g GROUP@SOURCE selects just one.
    """
    members = defaultdict(set)
    for r in state.repos:
        for g, src in r.memberships:
            if only and not fnmatch.fnmatchcase(src, only):
                continue
            members[f"{g}@{src}" if qualified else g].add((r.name, src))
    rows = []
    for g, v in sorted(members.items()):
        srcs = sorted({src for _, src in v})
        rows.append([g, str(len({n for n, _ in v})), ",".join(srcs),
                     " ".join(sorted({n for n, _ in v}))])
    if qualified:
        table([[r[0], r[1], r[3]] for r in rows], ["GROUP@SOURCE", "N", "REPOS"])
        return
    table(rows, ["GROUP", "N", "SOURCES", "REPOS"],
          styles={2: lambda x: {"fg": "yellow"} if "," in x else None})
    if any("," in r[2] for r in rows):
        click.echo("\nGroups in yellow merge several sources; see them apart with -q and select "
                   "one with -g GROUP@SOURCE.")


@repos.command(name="source")
@click.argument("kind", type=click.Choice(sources.SOURCE_TYPES))
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True))
@click.option("-g", "--group", "groups", multiple=True, metavar="GROUP",
              shell_complete=completers.complete_own_group,
              help="Tag every repo from the source with your GROUP (GROUP@config); repeatable.")
@click.option("--name", metavar="SOURCE",
              help="Name the source (default: from its path, eg 'xero' or 'dune-xero'); the "
                   "groups it makes are GROUP@SOURCE.  Only with one PATH.")
@click.option("--host", "hosts", multiple=True, metavar="GLOB",
              shell_complete=completers.complete_source_host,
              help="Use the source only on hosts whose short or full name matches GLOB "
                   "(default: every host); repeatable.")
@click.option("--depth", type=int, help="scan: how many directory levels to descend (default 3).")
@click.option("--spack-root", shell_complete=completers.complete_dir,
              help="spack: the Spack checkout that $spack means.")
@click.option("--remove", is_flag=True, help="Remove the sources for PATHS instead.")
@pass_state
def repos_source(state, kind, paths, groups, name, hosts, depth, spack_root, remove):
    """Add sources of repos to the config file, creating it if needed.

    \b
    KIND is one of:
      scan      git repos (checkouts or bare) under directory PATH
      mrconfig  the repos listed in a myrepos .mrconfig file PATH
      xero      the repos of the xero area PATH, with groups xero, spack, topic:NAME
      spack     the package repos named by the spack.yaml or repos.yaml PATH

    Each PATH is one source, as if the command were run once per PATH.  Running it again is
    harmless: a source is known by KIND and PATH, so a repeat changes nothing, and new -g
    groups or options are merged into the existing entry.  A repo found by several sources
    (eg scan ~/dev and scan ~/dev/foo) is still one repo, in the groups of all of them; 'mygits
    expert config' points out such overlaps.  The config written is the one in use (see
    --config), else ~/.config/mygits/config.toml.  With --host, one config can serve several
    machines: the source is skipped on other hosts.

    \b
    Examples:
      mygits repos source scan ~/dev ~/src
      mygits repos source xero --host wcgpu0 ~/dune/xero  # only on host wcgpu0
      mygits repos source xero ~/dune/xero ~/wc/xero      # named xero and wc-xero
      mygits repos source scan -g wct ~/dev/wire-cell-*
      mygits repos source --remove scan ~/src
    """
    if name and len(paths) > 1:
        raise click.UsageError("--name works with one PATH only")
    cfg = state.cfg
    changed = any(e.get("repeats") for e in cfg.named_sources())    # tidy those too
    for path in paths:
        pp = Path(path).expanduser().resolve()
        if remove:
            ok = cfg.remove_source(kind, pp)
            click.echo(f"{'removed' if ok else 'no such source'}: {kind} {pp}")
            changed |= ok
            continue
        what = cfg.put_source(kind, pp, groups, name, hosts, depth=depth, spack_root=spack_root)
        i = cfg.find_source(kind, pp)
        click.echo(f"{what}: {kind} {pp} as '{cfg.named_sources()[i]['name']}'")
        changed |= what != "unchanged"
    if changed:
        cfg.tidy_sources()
        p = cfg.save()
        state._repos = None
        n = len(state.repos)
        click.echo(f"wrote {p} ({n} repos in total)")


@repos.command(name="add")
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True))
@click.option("-g", "--group", "groups", multiple=True,
              shell_complete=completers.complete_own_group, help="Put the repos in GROUP; repeatable.")
@click.option("--name", help="Name to use (only with one PATH; default: directory name).")
@pass_state
def repos_add(state, paths, groups, name):
    """Add single repos to the config file by path.

    For many repos under one directory, 'mygits repos source scan DIR' is easier.
    """
    if name and len(paths) > 1:
        raise click.UsageError("--name works with one PATH only")
    cfg = state.cfg
    for p in paths:
        pp = Path(p).expanduser().resolve()
        if not sources.is_repo_dir(pp):
            raise click.ClickException(f"{pp} is not a git repo")
        n = name or (pp.name[:-4] if pp.name.endswith(".git") else pp.name)
        entry = {"path": str(pp)}
        if groups:
            entry["groups"] = list(groups)
        cfg.add_repo(n, entry)
        click.echo(f"added {n}: {pp}")
    cfg.save()


@repos.command(name="set")
@click.argument("repo", shell_complete=completers.complete_repo)
@click.option("--upstream", metavar="REMOTE", shell_complete=completers.complete_remote,
              help="The remote that is upstream.")
@click.option("--fork", metavar="REMOTE", shell_complete=completers.complete_remote,
              help="The remote that is your fork.")
@click.option("--owned/--not-owned", default=None,
              help="Whether you may push to upstream.")
@click.option("--policy", type=click.Choice(["land", "propose"]),
              help="How work reaches upstream's default branch, overriding [policy].")
@click.option("--default", "default_branch", metavar="BRANCH",
              shell_complete=completers.complete_default_branch,
              help="Upstream's default branch, when it cannot be detected.")
@click.option("--unset", multiple=True, type=click.Choice(["upstream", "fork", "owned", "policy", "default"]),
              help="Forget a pinned setting and go back to detection; repeatable.")
@pass_state
def repos_set(state, repo, upstream, fork, owned, policy, default_branch, unset):
    """Pin a repo's remote roles, push access, policy or default branch.

    Settings go in the repo's own git config (mygits.upstream, mygits.fork, mygits.owned,
    mygits.policy, mygits.default), so they travel with the repo and beat the config file.
    Example: an org repo you may push to is detected as not owned; 'mygits repos set NAME
    --owned' fixes that.  To set policy for many repos at once use [policy] in the config.
    """
    r = state.select((repo,))[0]
    vals = {"upstream": upstream, "fork": fork, "default": default_branch,
            "owned": None if owned is None else str(owned).lower(), "policy": policy}
    for role in ("upstream", "fork"):
        if vals[role] and vals[role] not in r.remotes:
            raise click.ClickException(f"{r.name} has no remote {vals[role]!r}; "
                                       f"it has {', '.join(r.remotes) or 'none'}")
    for k, v in vals.items():
        if v is not None:
            git.config_set(f"mygits.{k}", v, r.gitdir)
            click.echo(f"{r.name}: mygits.{k} = {v}")
    for k in unset:
        git.config_set(f"mygits.{k}", None, r.gitdir)
        click.echo(f"{r.name}: mygits.{k} unset")


# --- dev --------------------------------------------------------------------

@cli.group(name="dev")
def dev_group():
    """Manage directories of clones to develop in.

    Such a directory holds clones that are worked on together, a .mrconfig that lists them for
    mr (myrepos) and a .bwrap-cwd that lets a bwrap-cwd sandbox write to them.
    """


@dev_group.command(name="init", bare=True)
@click.argument("repos", nargs=-1, metavar="[REPO]...")
@click.option("-d", "--directory", default=".", show_default=True, metavar="DIR",
              type=click.Path(file_okay=False, path_type=Path), shell_complete=completers.complete_dir,
              help="The directory to initialize; made if missing.")
@pass_state
def dev_init(state, repos, directory):
    """Initialize a directory to develop in, and clone repos into it.

    REPO is the NAME of one of your GitHub repos, OWNER/NAME for anyone's, or a git URL (a local
    path must start with '/', './', '../' or '~').  GitHub repos are cloned with ssh.

    Each clone is listed in the directory's .mrconfig, for mr (myrepos), and .bwrap-cwd, which
    makes it writable in a bwrap-cwd sandbox, as is ~/.config/NAME if there is one.  If the
    directory is really outside $HOME (eg through a symlink), its .mrconfig is listed in
    ~/.mrtrust so that mr trusts it.

    Run it again to add repos.  Clones already there are left as they are, and the files are
    only added to.

    \b
    Examples:
      mygits dev init
      mygits dev init -d ~/dev/fixes mytool WireCell/wire-cell-toolkit
      mygits dev init https://gitlab.com/group/project.git
    """
    directory = directory.expanduser()
    try:
        specs = dev.parse_specs(repos, lambda: state.cfg.user())
    except ValueError as e:
        raise click.ClickException(str(e))

    def one(spec):
        try:
            return spec, dev.clone(directory, spec), None
        except git.GitError as e:
            return spec, None, e

    try:
        for file in dev.start(directory):
            click.echo(f"wrote {file}")
        done = []
        with ThreadPoolExecutor(state.jobs) as ex:
            for spec, cloned, err in ex.map(one, specs):
                if err:
                    click.secho(f"FAIL  {spec.name}: {err}", fg="red", err=True)
                else:
                    done.append(spec)
                    click.echo(f"ok    {spec.name}: {'cloned' if cloned else 'already there'}")
        for add, name in ((dev.add_myrepos, dev.MRCONFIG), (dev.add_sandbox, dev.BWRAP)):
            if add(directory, done):
                click.echo(f"added to {directory / name}")
        untrusted = dev.needs_trust(directory)
    except OSError as e:
        raise click.ClickException(str(e))
    if untrusted:
        try:
            dev.trust(untrusted)
        except OSError as e:
            raise click.ClickException(f"{e}\nadd this line to ~/.mrtrust yourself: {untrusted}")
        click.echo(f"added {untrusted} to ~/.mrtrust")
    if len(done) < len(specs):
        sys.exit(1)


# --- expert -----------------------------------------------------------------

@cli.group()
def expert():
    """Less common operations: pinning remote roles, rebasing, moving commits, config.

    These solve specific situations that 'mygits status' or the other commands point to.
    """


@expert.command(name="remotes")
@repo_args
@selection
@click.option("--pin", is_flag=True,
              help="Write the detected roles to git config, and make plain 'git push' go to "
                   "the fork (remote.pushDefault).")
@click.option("--rename", is_flag=True,
              help="Also rename the remotes to 'upstream' and 'fork'.  Tools that expect "
                   "'origin' (eg xero) may then need updating.")
@plan_options
@pass_state
def expert_remotes(state, repos, repo_opts, groups, everything, pin, rename, dry_run, yes):
    """Show and normalize which remote is upstream and which is your fork.

    Remote names vary from repo to repo ('origin' may be upstream in one and your fork in
    another); mygits works from roles instead.  Without --pin or --rename this only shows the
    roles detected.  With --pin the roles are fixed in git config and plain git fetches from
    upstream and pushes to the fork (git's triangular workflow).
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    if not (pin or rename):
        table([[r.name, r.kind, r.upstream or "-", r.fork or "-",
                git.config_get("remote.pushDefault", r.gitdir) or "-"] for r in sel],
              ["REPO", "POLICY", "UPSTREAM", "FORK", "PUSH DEFAULT"])
        return
    steps = []
    for r in sel:
        plan = []
        if rename:
            for role in ("upstream", "fork"):
                cur = getattr(r, role)
                if cur and cur != role:
                    if role in r.remotes:
                        steps.append(actions.Step(r, None, f"rename {cur} -> {role}",
                                                  skip=f"a remote named {role} exists"))
                    else:
                        plan.append(("rename", cur, role))
        if pin or rename:
            plan.append(("pin",))
        desc = "; ".join(f"rename {p[1]} -> {p[2]}" for p in plan if p[0] == "rename")
        desc = (desc + "; " if desc else "") + "pin roles" + (
            ", push to fork by default" if r.fork else "")

        def do(r=r, plan=plan):
            names = {"upstream": r.upstream, "fork": r.fork}
            for p in plan:
                if p[0] == "rename":
                    git.run("remote", "rename", p[1], p[2], cwd=r.gitdir)
                    names = {k: (p[2] if v == p[1] else v) for k, v in names.items()}
            for role, n in names.items():
                git.config_set(f"mygits.{role}", n, r.gitdir)
            if names["fork"]:
                git.config_set("remote.pushDefault", names["fork"], r.gitdir)
            return f"upstream={names['upstream']} fork={names['fork'] or '-'}"

        if r.upstream:
            steps.append(actions.Step(r, None, desc, do=do))
    run_plan(steps, dry_run, yes, "update")


@expert.command(name="rebase")
@repo_args
@selection
@_branch_opt(required=True, help_="The branches to rebase (a name or glob); repeatable.")
@click.option("--push", is_flag=True,
              help="Force-push (with lease) each rebased branch to where it was pushed.")
@plan_options
@pass_state
def expert_rebase(state, repos, repo_opts, groups, everything, branches, push, dry_run, yes):
    """Rebase branches onto upstream's latest default branch.

    Use while a pull request waits and upstream moves on, or before landing a branch that
    conflicts.  Works in the branch's worktree if it has one (which must be clean), else in a
    temporary one.  On conflict the rebase is undone and reported.  Fetch first.
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    state.analyze(sel)
    steps = [s for r in sel for s in actions.plan_rebase(r, branches, push)]
    run_plan(steps, dry_run, yes, "rebase")


@expert.command(name="branch-off")
@click.argument("new_branch")
@repo_args
@selection
@plan_options
@pass_state
def expert_branch_off(state, new_branch, repos, repo_opts, groups, everything, dry_run, yes):
    """Move commits made on a default branch onto NEW_BRANCH, so they can be proposed.

    The default branch goes back to upstream's, and a checkout of it switches to NEW_BRANCH
    (its files do not change).  Then 'mygits propose -b NEW_BRANCH' can send them upstream.
    """
    sel = _sel(state, repos, repo_opts, groups, everything)
    state.analyze(sel)
    steps = [s for r in sel for s in actions.plan_branch_off(r, new_branch)]
    run_plan(steps, dry_run, yes, "move")


@expert.command(name="config", bare=True)
@pass_state
def expert_config(state):
    """Show the config file in use, owners, and each source: its name, path, groups and repos.

    Also points out sources that overlap (a repo found by several sources is one repo, in all
    their groups) and sources that find nothing.
    """
    cfg = state.cfg
    click.echo(f"config:  {cfg.path if cfg.exists else '(none; scanning the current directory)'}")
    click.echo(f"owners:  {', '.join(sorted(cfg.owners())) or '(unknown; set [forge] users)'}")
    click.echo(f"fork remote name: {cfg.fork_remote}")
    found = defaultdict(set)
    for r in state.repos:
        for sc in r.scopes:
            found[sc].add(r.gitdir)
    click.echo(f"host:    {', '.join(sorted(config.hostnames()))}")
    named = cfg.named_sources() if cfg.exists else []
    here = {e["name"] for e in named if config.on_this_host(e)}
    hosts = any(config.source_hosts(e) is not None for e in named)
    rows = [[e["name"], e["type"], str(cfg.resolve(e.get("path", "."))),
             ",".join(e["groups"]),
             *([",".join(config.source_hosts(e) or ["*"])] if hosts else []),
             str(len(found[e["name"]])) if e["name"] in here else "-"] for e in named]
    if found.get(sources.CONFIG_SCOPE):
        rows.append([sources.CONFIG_SCOPE, "repos", "[repos.NAME]", "", *([""] if hosts else []),
                     str(len(found[sources.CONFIG_SCOPE]))])
    click.echo()
    table(rows, ["SOURCE", "TYPE", "PATH", "GROUPS", *(["HOSTS"] if hosts else []), "REPOS"])
    notes = []
    for a in found:
        for b in found:
            if a == b or not found[a]:
                continue
            both = found[a] & found[b]
            if both == found[a] and (len(found[a]) < len(found[b]) or a > b):
                notes.append(f"every repo of {a!r} is also found by {b!r}; "
                             f"{a!r} adds only its groups")
            elif both and a < b and both != found[b]:
                notes.append(f"{a!r} and {b!r} share {len(both)} repos")
    notes += [f"{e['name']!r} finds no repos" for e in named
              if e["name"] in here and not found[e["name"]]]
    notes += [f"{e['name']!r} is not for this host, so it is skipped" for e in named
              if e["name"] not in here]
    notes += [f"{e['name']!r} is in the config {e['repeats']} times (as one source); "
              f"'mygits repos source {e['type']} {e['path']}' tidies it"
              for e in named if e.get("repeats")]
    if notes:
        click.echo()
        for n in notes:
            click.echo(f"note: {n}")


# --- howto ------------------------------------------------------------------

def _howto_dir() -> Path | None:
    """The guides: shipped in the package, else in the source tree (editable install)."""
    for d in (Path(__file__).resolve().parent / "howtos",
              Path(__file__).resolve().parents[2] / "docs" / "howtos"):
        if d.is_dir():
            return d
    return None


def _pick(guides: list[tuple[Path, str]], at: int) -> int | None:
    """Let the user move a highlight over *guides* (path, title); the index
    chosen with ENTER, or None on q/ESC."""
    import curses

    def run(scr):
        curses.curs_set(0)
        curses.use_default_colors()
        width = max(len(p.stem) for p, _ in guides)
        cur, top = at, 0
        while True:
            h, w = scr.getmaxyx()
            rows = max(1, h - 2)
            top = min(max(top, cur - rows + 1), cur)
            scr.erase()
            scr.addnstr(0, 0, "mygits how-to guides   up/down j/k move, ENTER read, q quit",
                        w - 1, curses.A_BOLD)
            for i, (p, title) in enumerate(guides[top:top + rows]):
                line = f" {p.stem.ljust(width)}  {title}".ljust(w - 1)
                scr.addnstr(i + 1, 0, line, w - 1,
                            curses.A_REVERSE if top + i == cur else curses.A_NORMAL)
            scr.refresh()
            k = scr.getch()
            if k in (curses.KEY_UP, ord("k")):
                cur = max(0, cur - 1)
            elif k in (curses.KEY_DOWN, ord("j")):
                cur = min(len(guides) - 1, cur + 1)
            elif k in (curses.KEY_PPAGE,):
                cur = max(0, cur - rows)
            elif k in (curses.KEY_NPAGE, ord(" ")):
                cur = min(len(guides) - 1, cur + rows)
            elif k in (curses.KEY_HOME, ord("g")):
                cur = 0
            elif k in (curses.KEY_END, ord("G")):
                cur = len(guides) - 1
            elif k in (curses.KEY_ENTER, 10, 13):
                return cur
            elif k in (ord("q"), 27):
                return None

    return curses.wrapper(run)


@cli.command(bare=True)
@click.argument("topic", required=False, shell_complete=completers.complete_howto)
@click.option("-l", "--list", "plain", is_flag=True,
              help="Print the list instead of choosing from it.")
def howto(topic, plain):
    """Show the how-to guides.

    With no TOPIC, on a terminal, lists them to choose from: move with the arrow keys (or j/k),
    ENTER reads the highlighted guide in $PAGER and returns to the list, q quits.  Not on a
    terminal, or with -l, prints the list.  With TOPIC, shows the guide whose name contains
    it.
    """
    d = _howto_dir()
    if d is None:
        raise click.ClickException("the how-to guides were not found; reinstall mygits")
    guides = []
    for p in sorted(p for p in d.glob("*.md") if p.name != "index.md"):
        first = next((l for l in p.read_text().splitlines() if l.startswith("# ")), "# " + p.stem)
        guides.append((p, first[2:]))
    if not topic:
        if plain or not (sys.stdin.isatty() and sys.stdout.isatty()):
            table([[p.stem, t] for p, t in guides], ["GUIDE", "TITLE"])
            return
        at = 0
        while (at := _pick(guides, at)) is not None:
            click.echo_via_pager(guides[at][0].read_text())
        return
    hits = [p for p, _ in guides if topic in p.stem]
    if not hits:
        raise click.ClickException(f"no guide matches {topic!r}; see 'mygits howto'")
    click.echo_via_pager(hits[0].read_text()) if len(hits) == 1 else \
        table([[p.stem] for p in hits], ["MATCHING GUIDES"])


# With no arguments it prints the code for the current shell, not its help.
add_completions(cli, "mygits").bare = True


def main():
    cli(prog_name="mygits")


if __name__ == "__main__":
    main()
