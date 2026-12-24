"""Tests of what the shell can complete."""

from __future__ import annotations

import json

import pytest
from click.shell_completion import ShellComplete

from mygits import completers, config, model
from mygits.cli import cli

from conftest import git


def items(*words):
    """What completes the last of WORDS."""
    return ShellComplete(cli, {}, "mygits", "").get_completions(list(words[:-1]), words[-1])


def values(*words):
    return [i.value for i in items(*words)]


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(config, "DEFAULT_PATH", tmp_path / "conf" / "config.toml")

    def no_login():
        raise AssertionError("asked the network who you are")
    monkeypatch.setattr(config, "forge_login", no_login)
    monkeypatch.delenv("MYGITS_USER")


@pytest.fixture
def grouped(sandbox):
    """The sandbox with groups, a [repos] entry, a host and branches."""
    with (sandbox / "mygits.toml").open("a") as f:
        f.write('name = "dev"\ngroups = ["mine"]\n[groups]\nps = ["p*"]\n'
                f'[repos.up]\npath = "{sandbox}/alice/proj.git"\ngroups = ["bare"]\n'
                '[forge.hosts]\n"git.example.org" = {type = "gitea", token = "hunter2"}\n')
    for repo, branch in (("proj", "fix"), ("proj", "both"), ("tool", "both")):
        git("branch", branch, cwd=sandbox / "work" / repo)
    return sandbox


def test_repos_and_groups(grouped):
    assert values("status", "") == ["proj", "tool", "up"]
    assert values("status", "proj", "-r", "t") == ["tool"]
    assert values("status", "proj", "") == ["tool", "up"]
    assert [(i.value, i.help) for i in items("fetch", "-g", "")] == [
        ("bare", "up"), ("mine", "2 repos"), ("ps", "proj")]
    assert values("fetch", "-g", "ps@") == ["ps@config"]
    assert values("repos", "show", "p") == ["proj", "ps"]
    assert [i.type for i in items("status", "./w")] == ["dir"]


def test_same_repos_as_load(grouped, monkeypatch):
    git("worktree", "add", "-q", grouped / "work" / "wt", "fix", cwd=grouped / "work" / "proj")
    monkeypatch.setenv("MYGITS_USER", "me")
    cfg = config.Config(config.find())
    found = model.discover(cfg)
    quick = model.merge(cfg, found, [completers._locate(f.path) for f in found])
    assert [(r.name, r.gitdir, r.workdir, r.memberships) for r in quick] == [
        (r.name, r.gitdir, r.workdir, r.memberships) for r in model.load(cfg)]


def test_branches(grouped, monkeypatch):
    assert [(i.value, i.help) for i in items("land", "-a", "-b", "")] == [
        ("both", "2 repos"), ("fix", "proj"), ("main", "3 repos")]
    assert values("propose", "-b", "f") == ["fix"]              # nothing selected yet
    assert values("propose", "tool", "-b", "") == ["both", "main"]
    assert values("propose", "-g", "ps", "-b", "both", "--branch=") == ["fix", "main"]
    monkeypatch.chdir(grouped / "work" / "tool")
    assert values("sweep", "-b", "") == ["both", "main"]
    # A linked worktree narrows its repo to a branch.
    git("worktree", "add", "-q", grouped / "wt", "fix", cwd=grouped / "work" / "proj")
    assert values("sweep", "-p", str(grouped / "wt"), "-b", "") == ["fix"]


def test_repos_set(grouped):
    git("remote", "add", "web", "https://me:hunter2@example.org/o/n.git",
        cwd=grouped / "work" / "proj")
    assert values("repos", "set", "p") == ["proj"]
    got = items("repos", "set", "proj", "--fork", "")
    assert [i.value for i in got] == ["fork", "origin", "web"]
    assert got[2].help == "o/n"
    assert values("repos", "set", "proj", "--default", "") == ["main"]
    assert values("repos", "set", "--fork", "") == []           # of which repo?


def test_sources(grouped, monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "here")
    assert values("repos", "groups", "-s", "") == ["config", "dev"]
    assert values("repos", "add", "-g", "") == ["bare", "mine", "ps"]
    assert values("repos", "source", "scan", "--host", "") == ["here"]


def test_forge_hosts(grouped):
    forges = grouped / "cache" / "mygits" / "forges"
    forges.mkdir(parents=True)
    (forges / "gitlab.example.org.json").write_text("{}")
    (forges / "hosts.json").write_text(json.dumps({
        "gitlab.example.org": {"kind": "gitlab"}, "www.example.org": {"kind": "none"}}))
    assert values("prs", "clear", "") == ["gitlab.example.org"]
    assert values("prs", "list", "--host", "") == ["gitlab.example.org"]
    assert [(i.value, i.help) for i in items("prs", "sync", "git")] == [
        ("git.example.org", "gitea"), ("github.com", "github"), ("gitlab.com", "gitlab"),
        ("gitlab.example.org", "gitlab")]


def test_howto():
    got = items("howto", "tag")
    assert [i.value for i in got] == ["tag-repos-with-groups"]
    assert got[0].help and not got[0].help.startswith("#")


def test_given_config(grouped, monkeypatch):
    other = grouped / "other.toml"
    other.write_text(f'[repos.other]\npath = "{grouped}/work/tool"\n')
    assert values("--config", str(other), "status", "") == ["other"]
    monkeypatch.setenv("MYGITS_CONFIG", str(other))
    assert values("status", "") == ["other"]


ASKS = [("status",), ("status", "-g"), ("land", "-b"), ("repos", "show"), ("repos", "groups", "-s"),
        ("repos", "add", "-g"), ("repos", "set"), ("repos", "set", "x", "--fork"),
        ("prs", "clear")]


@pytest.mark.parametrize("text", [None, "not [valid", "sources = 3\nrepos = 3\n",
                                  '[[sources]]\ntype = "odd"\n'])
def test_unusable_config(tmp_path, monkeypatch, capfd, text):
    monkeypatch.chdir(tmp_path)
    if text:
        (tmp_path / "mygits.toml").write_text(text)
    before = sorted(tmp_path.rglob("*"))
    got = {ask: values(*ask, "") for ask in ASKS}
    if text and "odd" in text:                  # sources need not work to be named
        assert got.pop(("repos", "groups", "-s"))
    assert not any(got.values()), got
    assert sorted(tmp_path.rglob("*")) == before
    assert capfd.readouterr() == ("", "")


def test_without_config(sandbox, monkeypatch):
    (sandbox / "mygits.toml").unlink()
    monkeypatch.chdir(sandbox / "work")
    assert values("status", "to") == ["tool"]   # as found under the current directory
