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


BARE = {("status",), ("repos", "list"), ("repos", "groups"), ("expert", "config"), ("howto",)}


@pytest.mark.parametrize("path", [p for p, _ in all_commands()], ids=" ".join)
def test_no_args_is_help(mg, sandbox, path):
    if path in BARE:
        pytest.skip("runs without arguments")
    res = mg(*path)
    assert "Usage:" in res.output and "-h, --help" in res.output
    assert mg(*path, "-h").output == res.output


def test_roles(mg, sandbox):
    rows = {r["name"]: r for r in json.loads(mg("repos", "list", "--json").output)}
    assert rows["proj"]["kind"] == "contributed"
    assert rows["proj"]["upstream"] == "origin" and rows["proj"]["fork"] == "fork"
    assert rows["proj"]["default"] == "main"
    assert rows["tool"]["kind"] == "owned" and rows["tool"]["fork"] is None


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
    mg("repos", "set", "tool", "--contributed")
    assert json.loads(mg("repos", "list", "--json", "tool").output)[0]["kind"] == "contributed"
    mg("repos", "set", "tool", "--unset", "owned")
    assert json.loads(mg("repos", "list", "--json", "tool").output)[0]["kind"] == "owned"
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
    calls = []
    monkeypatch.setattr(forge, "ensure_fork",
                        lambda slug: calls.append(("fork", slug)) or "https://github.com/me/proj.git")
    monkeypatch.setattr(forge, "find_pr", lambda *a: None)
    monkeypatch.setattr(forge, "pr_state", lambda url: "OPEN")

    def create(slug, base, head, title, body, draft=False):
        calls.append(("pr", slug, base, head, title, body))
        return "https://github.com/alice/proj/pull/7"
    monkeypatch.setattr(forge, "create_pr", create)
    git("switch", "-q", "-c", "feature/nice-thing", cwd=proj)
    commit(proj, "a.txt", "1\n", "First")
    commit(proj, "b.txt", "2\n", "Second")
    assert "(new fork)" in mg("propose", "-n", "proj").output
    mg("propose", "-y", "proj")
    assert calls[0] == ("fork", "alice/proj")
    assert calls[1][:5] == ("pr", "alice/proj", "main", "me:feature/nice-thing", "Nice thing")
    assert "- First\n- Second" in calls[1][5]
    assert g.rev("feature/nice-thing", sandbox / "me" / "proj.git")
    assert states(mg)[("proj", "feature/nice-thing")] == "proposed"
    commit(proj, "a.txt", "3\n", "Third")
    assert "push 1 new commit to PR" in mg("propose", "-n", "proj").output
    mg("propose", "-y", "proj")
    assert len([c for c in calls if c[0] == "pr"]) == 1
    assert states(mg)[("proj", "feature/nice-thing")] == "proposed"


def test_sweep_never_removes_main_checkout(mg, sandbox):
    tool = sandbox / "work" / "tool"
    git("switch", "-q", "-c", "done", cwd=tool)       # absorbed: no commits of its own
    res = mg("sweep", "-y", "--worktrees", "tool")
    assert "switch that to another branch" in res.output
    assert (tool / "t.txt").exists() and "done" in git("branch", cwd=tool)
