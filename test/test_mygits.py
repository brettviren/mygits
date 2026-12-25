"""End-to-end tests of mygits on a sandbox of local repos."""

from __future__ import annotations

import json

import click
import pytest

from mygits.cli import cli
from mygits import git as g

from conftest import commit, git


def states(mg, *args):
    rows = json.loads(mg("status", "--json", "-l", *args).output)
    return {(r["name"], b["name"]): b["state"] for r in rows for b in r["branches"]}


def all_commands(group=cli, prefix=()):
    for name, cmd in group.commands.items():
        yield prefix + (name,), cmd
        if isinstance(cmd, click.Group):
            yield from all_commands(cmd, prefix + (name,))


BARE = {("status",), ("repos", "list"), ("repos", "groups"), ("expert", "config"), ("howto",),
        ("prs", "list"), ("prs", "check"), ("completions",), ("dev", "init")}


@pytest.mark.parametrize("path", [p for p, _ in all_commands()], ids=" ".join)
def test_no_args_is_help(mg, sandbox, path):
    if path in BARE:
        pytest.skip("runs without arguments")
    res = mg(*path)
    assert "Usage:" in res.output and "-h, --help" in res.output
    assert mg(*path, "-h").output == res.output


def test_roles(mg, sandbox):
    rows = {r["name"]: r for r in json.loads(mg("repos", "list", "--json").output)}
    assert rows["proj"]["kind"] == "propose" and not rows["proj"]["owned"]
    assert rows["proj"]["upstream"] == "origin" and rows["proj"]["fork"] == "fork"
    assert rows["proj"]["default"] == "main"
    assert rows["tool"]["kind"] == "land" and rows["tool"]["fork"] is None
    assert rows["tool"]["owned"] and rows["tool"]["policy_from"] == "owned"


def test_states_and_propose_patches(mg, sandbox):
    proj = sandbox / "work" / "proj"
    git("switch", "-q", "-c", "fix", cwd=proj)
    commit(proj, "a.txt", "a fixed\n", "Fix a")
    assert states(mg)[("proj", "fix")] == "local"
    out = mg("status").output
    assert "mygits propose proj" in out
    # Upstream is not GitHub: propose falls back to patch files.
    res = mg("propose", "-y", "proj")
    assert "patches in" in res.output
    patches = list((sandbox / "cache" / "mygits" / "patches" / "proj" / "fix").glob("*.patch"))
    assert len(patches) == 1 and "Fix a" in patches[0].read_text()


def test_pushed_unpushed(mg, sandbox):
    proj = sandbox / "work" / "proj"
    git("switch", "-q", "-c", "fix", cwd=proj)
    commit(proj, "a.txt", "a1\n")
    git("push", "-q", "fork", "fix", cwd=proj)
    assert states(mg)[("proj", "fix")] == "pushed"
    commit(proj, "a.txt", "a2\n")
    assert states(mg)[("proj", "fix")] == "unpushed"


def test_land_fast_forward_then_sweep(mg, sandbox):
    tool = sandbox / "work" / "tool"
    git("switch", "-q", "-c", "dev", cwd=tool)
    tip = commit(tool, "t.txt", "t2\n")
    git("switch", "-q", "main", cwd=tool)
    assert "mygits land -b dev tool" in mg("status").output
    plan = mg("land", "-n", "-b", "dev", "-a").output
    assert "fast-forward origin/main by 1 commit" in plan
    mg("land", "-y", "-b", "dev", "tool")
    assert git("rev-parse", "main", cwd=sandbox / "me" / "tool.git") == tip
    assert git("rev-parse", "main", cwd=tool) == tip        # local main followed
    assert states(mg)[("tool", "dev")] == "absorbed"
    mg("sweep", "-y", "tool")
    assert "dev" not in git("branch", cwd=tool)


def test_land_merge_and_conflict(mg, sandbox):
    tool = sandbox / "work" / "tool"
    other = sandbox / "other"
    git("clone", "-q", sandbox / "me" / "tool.git", other, cwd=sandbox)
    commit(other, "u.txt", "upstream moved\n")
    git("push", "-q", "origin", "main", cwd=other)
    git("switch", "-q", "-c", "dev", cwd=tool)
    commit(tool, "t.txt", "t2\n")
    git("fetch", "-q", "origin", cwd=tool)
    assert "merge 1 commit into" in mg("land", "-n", "-b", "dev", "tool").output
    mg("land", "-y", "-b", "dev", "tool")
    up = sandbox / "me" / "tool.git"
    assert git("show", "main:t.txt", cwd=up) == "t2"
    assert git("show", "main:u.txt", cwd=up) == "upstream moved"
    # A conflicting branch is skipped.
    git("switch", "-q", "-c", "clash", "origin/main~1", cwd=tool)
    commit(tool, "t.txt", "other\n")
    git("fetch", "-q", "origin", cwd=tool)
    assert "conflicts with" in mg("land", "-n", "-b", "clash", "tool").output


def test_squash_merge_is_absorbed(mg, sandbox):
    proj = sandbox / "work" / "proj"
    git("switch", "-q", "-c", "fix", cwd=proj)
    commit(proj, "a.txt", "a1\n")
    commit(proj, "b.txt", "b1\n")
    # Upstream squash-merges the work.
    up = sandbox / "upclone"
    git("clone", "-q", sandbox / "alice" / "proj.git", up, cwd=sandbox)
    (up / "a.txt").write_text("a1\n")
    (up / "b.txt").write_text("b1\n")
    git("commit", "-qam", "Squashed fix", cwd=up)
    git("push", "-q", "origin", "main", cwd=up)
    mg("fetch", "proj")
    assert states(mg)[("proj", "fix")] == "absorbed"


def test_sweep_deletes_fork_copy_and_respects_worktrees(mg, sandbox):
    proj = sandbox / "work" / "proj"
    git("branch", "done1", cwd=proj)
    git("push", "-q", "fork", "done1", cwd=proj)
    git("fetch", "-q", "fork", cwd=proj)
    git("worktree", "add", "-q", sandbox / "wt", "-b", "done2", cwd=proj)
    plan = mg("sweep", "-n", "proj").output
    assert "remote fork/done1" in plan and "checked out at" in plan
    mg("sweep", "-y", "proj")
    assert "done1" not in git("branch", cwd=proj)
    assert "done1" not in git("branch", cwd=sandbox / "me" / "proj.git")
    mg("sweep", "-y", "--worktrees", "proj")
    assert not (sandbox / "wt").exists()


def test_branch_off(mg, sandbox):
    proj = sandbox / "work" / "proj"
    commit(proj, "a.txt", "oops on main\n")
    assert "expert branch-off NEW proj" in mg("status").output
    mg("expert", "branch-off", "-y", "my-fix", "proj")
    assert git("branch", "--show-current", cwd=proj) == "my-fix"
    assert git("rev-parse", "main", cwd=proj) == git("rev-parse", "origin/main", cwd=proj)
    assert states(mg)[("proj", "my-fix")] == "local"


def test_rebase(mg, sandbox):
    proj = sandbox / "work" / "proj"
    git("switch", "-q", "-c", "fix", cwd=proj)
    commit(proj, "a.txt", "a1\n")
    git("switch", "-q", "main", cwd=proj)
    up = sandbox / "upclone"
    git("clone", "-q", sandbox / "alice" / "proj.git", up, cwd=sandbox)
    commit(up, "c.txt", "c\n")
    git("push", "-q", "origin", "main", cwd=up)
    mg("fetch", "proj")
    mg("expert", "rebase", "-y", "-b", "fix", "proj")
    assert g.is_ancestor("origin/main", "fix", proj)


def test_run(mg, sandbox):
    res = mg("run", "-a", "echo $MYGITS_REPO:$MYGITS_DEFAULT")
    assert "proj:main" in res.output and "tool:main" in res.output
    assert mg("run", "-r", "tool", "false", ok=False).exit_code == 1


def test_lock_roundtrip(mg, sandbox):
    tool = sandbox / "work" / "tool"
    lockf = sandbox / "eco.lock"
    mg("lock", "save", "-a", "-o", lockf)
    assert mg("lock", "check", lockf).exit_code == 0
    commit(tool, "t.txt", "local only\n")
    res = mg("lock", "check", lockf, ok=False)
    assert res.exit_code == 1 and "moved" in res.output
    res = mg("lock", "save", "tool")
    assert 'on = "local"' in res.output and "not reproducible" in res.output
    out = mg("lock", "restore", lockf, sandbox / "restored").output
    assert "at " in out
    assert (sandbox / "restored" / "proj" / "a.txt").read_text() == "a\n"


def test_repos_set_and_source(mg, sandbox):
    mg("repos", "set", "tool", "--not-owned")
    assert json.loads(mg("repos", "list", "--json", "tool").output)[0]["kind"] == "propose"
    mg("repos", "set", "tool", "--unset", "owned")
    assert json.loads(mg("repos", "list", "--json", "tool").output)[0]["kind"] == "land"
    assert mg("repos", "set", "tool", "--fork", "nope", ok=False).exit_code == 1


def test_expert_remotes_pin(mg, sandbox):
    proj = sandbox / "work" / "proj"
    mg("expert", "remotes", "-y", "--pin", "proj")
    assert g.config_get("remote.pushDefault", proj) == "fork"
    assert g.config_get("mygits.upstream", proj) == "origin"


def test_mrconfig_and_xero_sources(mg, sandbox, tmp_path):
    from mygits import sources
    mr = sandbox / ".mrconfig"
    mr.write_text("[DEFAULT]\njobs = 2\n\n[work/proj]\ncheckout = git clone x proj\n")
    assert [f.name for f in sources.mrconfig(mr)] == ["proj"]
    area = sandbox / "area"
    (area / "repos").mkdir(parents=True)
    git("clone", "-q", "--bare", sandbox / "alice" / "proj.git", area / "repos" / "proj.git",
        cwd=sandbox)
    (area / "xero.toml").write_text('[repos.proj]\nurl = "x"\n')
    (area / "topics" / "t1").mkdir(parents=True)
    (area / "topics" / "t1" / "topic.toml").write_text('[source.proj]\nref = "main"\n')
    found = sources.xero(area)
    assert found[0].groups == {"xero", "topic:t1"} and found[0].refs == {"topic:t1": "main"}


def test_spack_source(sandbox):
    from mygits import sources
    env = sandbox / "env"
    env.mkdir()
    (env / "spack.yaml").write_text(
        f"spack:\n  repos:\n    p: {sandbox}/work/proj/sub\n    q:\n      git: x\n")
    (sandbox / "work" / "proj" / "sub").mkdir()
    found = sources.spack(env / "spack.yaml")
    assert [f.name for f in found] == ["proj"] and found[0].groups == {"spack"}


def test_url_parsing():
    u = g.parse_url("git@github.com:Owner/Name.git")
    assert (u.host, u.owner, u.name, u.is_github) == ("github.com", "Owner", "Name", True)
    u = g.parse_url("https://github.com/o/n")
    assert u.slug == "o/n"
    assert g.same_project("git@github.com:o/n.git", "https://github.com/o/n")


def test_propose_github(mg, sandbox, monkeypatch):
    """GitHub flow with gh stubbed and github.com URLs mapped onto the sandbox."""
    from mygits import forge
    proj = sandbox / "work" / "proj"
    git("config", f"url.{sandbox}/.insteadOf", "https://github.com/", cwd=proj)
    git("remote", "set-url", "origin", "https://github.com/alice/proj.git", cwd=proj)
    git("remote", "remove", "fork", cwd=proj)
    calls, made = [], {}
    G = forge.GitHub
    monkeypatch.setattr(G, "login", lambda self: "me")
    monkeypatch.setattr(G, "mine", lambda self, since: list(made.values()))
    monkeypatch.setattr(G, "get", lambda self, url: made.get(url))
    monkeypatch.setattr(G, "find", lambda self, *a: None)
    monkeypatch.setattr(G, "fork", lambda self, base, ssh=True:
                        calls.append(("fork", base)) or "https://github.com/me/proj.git")

    def create(self, base, base_branch, head, branch, title, body, draft=False):
        calls.append(("pr", base, base_branch, head, branch, title, body))
        sha = g.rev(f"refs/heads/{branch}", proj)
        p = forge.Proposal("github.com", 7, "https://github.com/alice/proj/pull/7", base,
                           base_branch, head, branch, sha, updated=forge.now())
        made[p.url] = self._stamp(p)
        return p
    monkeypatch.setattr(G, "create", create)
    git("switch", "-q", "-c", "feature/nice-thing", cwd=proj)
    commit(proj, "a.txt", "1\n", "First")
    commit(proj, "b.txt", "2\n", "Second")
    assert "(new fork)" in mg("propose", "-n", "proj").output
    mg("propose", "-y", "proj")
    assert calls[0] == ("fork", "alice/proj")
    assert calls[1][:6] == ("pr", "alice/proj", "main", "me/proj", "feature/nice-thing",
                            "Nice thing")
    assert "- First\n- Second" in calls[1][6]
    assert g.rev("feature/nice-thing", sandbox / "me" / "proj.git")
    # The cache says proposed, read without asking the forge.
    monkeypatch.setattr(G, "mine", lambda self, since: pytest.fail("network"))
    assert states(mg)[("proj", "feature/nice-thing")] == "proposed"
    assert "1 proposal" not in mg("prs", "check").output
    listed = mg("prs", "list").output
    assert "alice/proj#7" in listed and "proj feature/nice-thing" in listed
    commit(proj, "a.txt", "3\n", "Third")
    monkeypatch.setattr(G, "mine", lambda self, since: list(made.values()))
    assert "push 1 new commit to PR" in mg("propose", "-n", "proj").output
    mg("propose", "-y", "proj")
    assert len([c for c in calls if c[0] == "pr"]) == 1
    assert states(mg)[("proj", "feature/nice-thing")] == "proposed"
    # The forge moved on (merged); a sync sees it.
    made["https://github.com/alice/proj/pull/7"].state = "MERGED"
    mg("prs", "sync", "github.com")
    assert states(mg)[("proj", "feature/nice-thing")] == "merged"


def test_sweep_never_removes_main_checkout(mg, sandbox):
    tool = sandbox / "work" / "tool"
    git("switch", "-q", "-c", "done", cwd=tool)       # absorbed: no commits of its own
    res = mg("sweep", "-y", "--worktrees", "tool")
    assert "switch that to another branch" in res.output
    assert (tool / "t.txt").exists() and "done" in git("branch", cwd=tool)


def _policy(mg, name):
    r = json.loads(mg("repos", "list", "--json", name).output)[0]
    return r["policy"], r["policy_from"]


def test_policy_per_org_and_per_repo(mg, sandbox):
    cfg = sandbox / "mygits.toml"
    cfg.write_text(cfg.read_text() + '[policy]\nme = "propose"\n')
    assert _policy(mg, "tool") == ("propose", "[policy] me")
    cfg.write_text(cfg.read_text() + '"me/to*" = "land"\n')       # owner/name beats owner
    assert _policy(mg, "tool") == ("land", "[policy] me/to*")
    mg("repos", "set", "tool", "--policy", "propose")              # the repo beats [policy]
    assert _policy(mg, "tool") == ("propose", "repo setting")
    mg("repos", "set", "tool", "--unset", "policy")
    assert _policy(mg, "tool") == ("land", "[policy] me/to*")
    cfg.write_text(cfg.read_text() + '"alice/*" = "sometimes"\n')
    assert "unknown policy 'sometimes'" in mg("status", "-l").output


def test_override_policy(mg, sandbox):
    cfg = sandbox / "mygits.toml"
    cfg.write_text(cfg.read_text() + '[policy]\nme = "propose"\n')
    tool = sandbox / "work" / "tool"
    git("switch", "-q", "-c", "dev", cwd=tool)
    tip = commit(tool, "t.txt", "t2\n")
    st = mg("status").output
    assert "mygits propose tool" in st and "land" not in st.split("Next:")[1]
    plan = mg("land", "-n", "-b", "dev", "tool").output
    assert "policy is propose ([policy] me)" in plan and "--override-policy" in plan
    # The policy lands nothing; the override does, since 'me' may push upstream.
    mg("land", "-y", "--override-policy", "-b", "dev", "tool")
    assert git("rev-parse", "main", cwd=sandbox / "me" / "tool.git") == tip
    # And the other way: propose in a repo whose policy is land.
    cfg.write_text(cfg.read_text().replace('me = "propose"', 'me = "land"'))
    git("switch", "-q", "-c", "risky", cwd=tool)
    commit(tool, "t.txt", "t3\n")
    assert "policy is land" in mg("propose", "-n", "-b", "risky", "tool").output
    out = mg("propose", "-y", "--override-policy", "-b", "risky", "tool").output
    assert "patches in" in out          # a local upstream gets patches


def test_propose_from_upstream_when_owned(mg, sandbox, monkeypatch):
    """An org repo you may push to, with policy propose: the PR comes from a
    branch on upstream itself, and no fork is made."""
    from mygits import forge
    proj = sandbox / "work" / "proj"
    git("config", f"url.{sandbox}/.insteadOf", "https://github.com/", cwd=proj)
    git("remote", "set-url", "origin", "https://github.com/alice/proj.git", cwd=proj)
    git("remote", "remove", "fork", cwd=proj)
    cfg = sandbox / "mygits.toml"
    cfg.write_text('[forge]\norgs = ["alice"]\n[policy]\nalice = "propose"\n' + cfg.read_text())
    calls = []
    G = forge.GitHub
    monkeypatch.setattr(G, "login", lambda self: "me")
    monkeypatch.setattr(G, "mine", lambda self, since: [])
    monkeypatch.setattr(G, "get", lambda self, url: None)
    monkeypatch.setattr(G, "find", lambda self, *a: None)
    monkeypatch.setattr(G, "fork", lambda self, *a, **k: calls.append("fork"))
    monkeypatch.setattr(G, "create", lambda self, base, bb, head, branch, *a, **k:
                        calls.append(("pr", head, branch)) or forge.Proposal(
                            "github.com", 8, "https://github.com/alice/proj/pull/8", base, bb,
                            head, branch))
    git("switch", "-q", "-c", "fix", cwd=proj)
    commit(proj, "a.txt", "1\n")
    assert "push to origin, open PR to alice/proj main" in mg("propose", "-n", "proj").output
    mg("propose", "-y", "proj")
    assert calls == [("pr", "alice/proj", "fix")]
    assert g.rev("fix", sandbox / "alice" / "proj.git")


def _area(sandbox, where, ref):
    """A xero area at sandbox/WHERE/xero holding a bare proj, in topic 'demo' at REF."""
    area = sandbox / where / "xero"
    (area / "repos").mkdir(parents=True)
    git("clone", "-q", "--bare", sandbox / "alice" / "proj.git", area / "repos" / "proj.git",
        cwd=sandbox)
    if ref != "main":
        git("tag", ref, "main", cwd=area / "repos" / "proj.git")
    (area / "xero.toml").write_text('[repos.proj]\nurl = "x"\n')
    (area / "topics" / "demo").mkdir(parents=True)
    (area / "topics" / "demo" / "topic.toml").write_text(f'[source.proj]\nref = "{ref}"\n')
    return area


def test_source_is_idempotent_and_takes_many_paths(mg, sandbox):
    cfg = sandbox / "mygits.toml"
    cfg.write_text("")
    a, b = sandbox / "work" / "proj", sandbox / "work" / "tool"
    out = mg("repos", "source", "scan", a, b).output
    assert out.count("added:") == 2 and "as 'proj'" in out and "as 'tool'" in out
    text = cfg.read_text()
    out = mg("repos", "source", "scan", a, b).output
    assert out.count("unchanged:") == 2 and "wrote" not in out and cfg.read_text() == text
    assert "updated:" in mg("repos", "source", "scan", "-g", "x", a).output
    mg("repos", "source", "scan", "-g", "y", a)
    assert 'groups = ["x", "y"]' in cfg.read_text()
    mg("repos", "source", "scan", "--remove", b)
    assert cfg.read_text().count("[[sources]]") == 1
    # An overlapping source: one repo, groups of both, and expert config says so.
    mg("repos", "source", "scan", "-g", "all", sandbox / "work")
    rows = {r["name"]: r for r in json.loads(mg("repos", "list", "--json").output)}
    assert set(rows) == {"proj", "tool"}
    assert rows["proj"]["groups"] == ["all", "x", "y"]
    assert rows["proj"]["qgroups"] == ["all@config", "x@config", "y@config"]
    assert "every repo of 'proj' is also found by 'work'" in mg("expert", "config").output


def test_group_collisions_and_qualifiers(mg, sandbox):
    cfg = sandbox / "mygits.toml"
    cfg.write_text("")
    mg("repos", "source", "xero", _area(sandbox, "dune", "main"), _area(sandbox, "wc", "v1"))
    mg("repos", "source", "scan", "-g", "spack", sandbox / "work" / "tool")
    names = sorted(r["name"] for r in json.loads(mg("repos", "list", "--json").output))
    assert names == ["proj@wc-xero", "proj@xero", "tool"]
    out = mg("repos", "groups").output
    assert "topic:demo  2  wc-xero,xero" in out and "merge several sources" in out
    q = mg("repos", "groups", "-q").output
    assert "topic:demo@xero" in q and "topic:demo@wc-xero" in q and "spack@config" in q
    # Plain names select across sources, with a note; qualified ones pick one.
    res = mg("repos", "list", "-g", "topic:demo")
    assert "comes from 2 sources" in res.stderr and "proj@xero" in res.stdout
    one = mg("repos", "list", "-g", "topic:demo@wc-xero").output
    assert "proj@wc-xero" in one and "proj@xero " not in one
    assert "matches 2 repos" in mg("repos", "list", "proj").stderr
    # Locks take the ref of the qualified group.
    lockf = sandbox / "l.lock"
    mg("lock", "save", "-g", "topic:demo@wc-xero", "-o", lockf)
    assert '[repos."proj@wc-xero"]' in lockf.read_text() and 'ref = "v1"' in lockf.read_text()
    # status shows each repo's groups.
    st = mg("status", "-l", "-r", "tool").output
    assert "GROUPS" in st.splitlines()[0] and "spack" in st
    # repos show takes a group.
    shown = mg("repos", "show", "topic:demo@xero").output
    assert "topic:demo@xero" in shown and "xero (xero:" in shown


def test_repos_name_from_config_wins(mg, sandbox):
    cfg = sandbox / "mygits.toml"
    cfg.write_text(cfg.read_text() + f'[repos.mytool]\npath = "{sandbox}/work/tool"\n')
    names = sorted(r["name"] for r in json.loads(mg("repos", "list", "--json").output))
    assert names == ["mytool", "proj"]


def test_repeated_source_entries_are_one_and_get_tidied(mg, sandbox):
    cfg = sandbox / "mygits.toml"
    work = sandbox / "work"
    cfg.write_text(f'[[sources]]\ntype = "scan"\npath = "{work}"\ngroup = "a"\n'
                   f'[[sources]]\ntype = "scan"\npath = "{work}"\ngroups = ["b"]\n')
    out = mg("expert", "config").output
    assert "in the config 2 times" in out and "finds no repos" not in out
    assert json.loads(mg("repos", "list", "--json", "tool").output)[0]["groups"] == ["a", "b"]
    mg("repos", "source", "scan", work)
    text = cfg.read_text()
    assert text.count("[[sources]]") == 1 and 'groups = ["a", "b"]' in text
    assert 'name = "work"' in text


def test_default_selection_is_the_current_directory(mg, sandbox, monkeypatch):
    def names(*args):
        return sorted(r["name"] for r in json.loads(mg("repos", "list", "--json", *args).output))
    assert names() == ["proj", "tool"]                       # cwd holds both
    monkeypatch.chdir(sandbox / "work" / "tool")
    assert names() == ["tool"]                               # the repo holding cwd
    monkeypatch.chdir(sandbox / "alice")
    res = mg("repos", "list", ok=False)
    assert res.exit_code == 1 and "no repos under the current directory" in res.output
    # Any selector replaces the default; selectors are a union.
    assert names("-a") == ["proj", "tool"]
    assert names("-p", sandbox / "work" / "proj") == ["proj"]
    assert names("-p", sandbox / "work" / "proj", "-p", sandbox / "work" / "tool") == \
        ["proj", "tool"]
    assert names("-r", "proj", "-p", sandbox / "work" / "tool") == ["proj", "tool"]
    assert names("-r", "proj", "-r", "tool") == ["proj", "tool"]
    # An action command with options but no selector uses the cwd too.
    monkeypatch.chdir(sandbox / "work" / "tool")
    git("switch", "-q", "-c", "dev", cwd=sandbox / "work" / "tool")
    commit(sandbox / "work" / "tool", "t.txt", "t2\n")
    assert "fast-forward" in mg("land", "-n", "-b", "dev").output


def test_path_selects_by_worktree(mg, sandbox):
    """A repo whose worktree is under PATH is selected, though its git dir is elsewhere."""
    wt = sandbox / "elsewhere" / "proj-wt"
    git("worktree", "add", "-q", "-b", "wt", wt, cwd=sandbox / "work" / "proj")
    out = json.loads(mg("repos", "list", "--json", "-p", sandbox / "elsewhere").output)
    assert [r["name"] for r in out] == ["proj"]


def test_worktrees_narrow_the_selection(mg, sandbox, monkeypatch):
    """A path into a linked worktree selects that worktree's branch, not the whole repo."""
    proj, wts = sandbox / "work" / "proj", sandbox / "wts"
    git("worktree", "add", "-q", "-b", "feat", wts / "feat", cwd=proj)
    commit(wts / "feat", "f.txt", "f\n")
    git("branch", "other", cwd=proj)
    git("worktree", "add", "-q", "--detach", wts / "det", cwd=proj)
    commit(wts / "det", "d.txt", "d\n")
    git("checkout", "-q", "-b", "other2", cwd=proj)
    commit(proj, "o.txt", "o\n")
    whole = states(mg, "-r", "proj")
    assert {("proj", "feat"), ("proj", "other"), ("proj", "main")} <= set(whole)
    # Under PATH: the linked worktrees there; the detached one is a row of its own.
    rows = json.loads(mg("status", "--json", "-l", "-p", wts).output)
    assert [b["name"] for b in rows[0]["branches"]] == ["feat"]
    assert [w["state"] for w in rows[0]["detached"]] == ["detached"]
    assert states(mg, "-p", wts / "feat") == {("proj", "feat"): "local"}
    # The default (cwd) inside a linked worktree is that worktree.
    monkeypatch.chdir(wts / "feat")
    assert states(mg) == {("proj", "feat"): "local"}
    assert "mygits propose -p ." in mg("status").output
    monkeypatch.chdir(wts / "det")
    out = mg("status").output
    assert "detached" in out and f"git -C {wts / 'det'} switch -c NEW" in out
    # The main checkout (or anything naming the repo) is the whole repo.
    monkeypatch.chdir(proj)
    assert set(states(mg)) == set(whole)
    # The union keeps the widest.
    monkeypatch.chdir(sandbox)
    assert set(states(mg, "-p", wts / "feat", "-r", "proj")) == set(whole)
    shown = mg("repos", "show", "-p", wts / "feat").output
    assert "1 branch of" in shown and f"*  {wts / 'feat'}" in shown
    lockf = sandbox / "f.lock"
    mg("lock", "save", "-p", wts / "feat", "-o", lockf)
    assert 'ref = "feat"' in lockf.read_text()


def test_topic_group_selects_its_worktree(mg, sandbox):
    """A xero topic linking a repo's worktree selects just that branch."""
    area = _area(sandbox, "dune", "main")
    bare = area / "repos" / "proj.git"
    git("worktree", "add", "-q", "-b", "feat", area / "branches" / "proj" / "feat", cwd=bare)
    git("worktree", "add", "-q", "-b", "else", area / "branches" / "proj" / "else", cwd=bare)
    for b in ("feat", "else"):
        git("config", "user.email", "me@example.org", cwd=area / "branches" / "proj" / b)
        commit(area / "branches" / "proj" / b, f"{b}.txt", "x\n")
    (area / "topics" / "demo" / "topic.toml").write_text('[source.proj]\nref = "feat"\n')
    (area / "topics" / "demo" / "source").mkdir()
    (area / "topics" / "demo" / "source" / "proj").symlink_to("../../../branches/proj/feat")
    cfg = sandbox / "mygits.toml"
    cfg.write_text("")
    mg("repos", "source", "xero", area)
    assert states(mg, "-g", "topic:demo") == {("proj", "feat"): "local"}
    assert states(mg, "-p", area / "topics" / "demo") == {("proj", "feat"): "local"}
    assert ("proj", "else") in states(mg, "-g", "xero")


def test_sweep_leaves_worktrees_topics_use(mg, sandbox):
    """A finished branch a xero topic links to is not swept; the hint is 'xero source switch'."""
    area = _area(sandbox, "dune", "main")
    bare = area / "repos" / "proj.git"
    git("worktree", "add", "-q", "-b", "done", area / "branches" / "proj" / "done", cwd=bare)
    (area / "topics" / "demo" / "topic.toml").write_text('[source.proj]\nref = "done"\n')
    (area / "topics" / "demo" / "source").mkdir()
    (area / "topics" / "demo" / "source" / "proj").symlink_to("../../../branches/proj/done")
    (sandbox / "mygits.toml").write_text("")
    mg("repos", "source", "xero", area)
    assert states(mg, "-g", "topic:demo") == {("proj", "done"): "absorbed"}
    out = mg("status", "-g", "topic:demo").output
    assert "xero source switch -t demo proj main" in out and "mygits sweep" not in out
    out = mg("sweep", "-y", "--worktrees", "-g", "xero").output
    assert "used by topic:demo" in out and (area / "branches" / "proj" / "done").is_dir()


def test_sources_apply_only_on_their_hosts(mg, sandbox, monkeypatch):
    cfg = sandbox / "mygits.toml"
    work = sandbox / "work"
    cfg.write_text(f'[[sources]]\ntype = "scan"\npath = "{work / "proj"}"\n'
                   f'hosts = ["wcgpu*", "*.example.org"]\n'
                   f'[[sources]]\ntype = "scan"\npath = "{work / "tool"}"\nhosts = "other"\n')

    def names():
        return sorted(r["name"] for r in json.loads(mg("repos", "list", "--json", "-a").output))
    monkeypatch.setenv("MYGITS_HOST", "wcgpu0")
    assert names() == ["proj"]
    monkeypatch.setenv("MYGITS_HOST", "box.example.org")          # by full name
    assert names() == ["proj"]
    monkeypatch.setenv("MYGITS_HOST", "Other.lan")                # by short name, any case
    assert names() == ["tool"]
    out = mg("expert", "config").output
    assert "HOSTS" in out and "'proj' is not for this host" in out
    assert "'proj' finds no repos" not in out
    # --host adds to a source's hosts; a source without hosts is on every host.
    mg("repos", "source", "scan", "--host", "wcgpu1", work / "tool")
    assert 'hosts = ["other", "wcgpu1"]' in cfg.read_text()
    mg("repos", "source", "scan", "--host", "x", work)
    assert 'hosts = ["x"]' in cfg.read_text()
    monkeypatch.setenv("MYGITS_HOST", "nowhere")
    assert "no repos" in mg("repos", "list", "-a", ok=False).output
    # Entries repeated by hand merge their hosts; one without hosts means any.
    cfg.write_text(f'[[sources]]\ntype = "scan"\npath = "{work}"\nhosts = ["a"]\n'
                   f'[[sources]]\ntype = "scan"\npath = "{work}"\n')
    assert names() == ["proj", "tool"]
